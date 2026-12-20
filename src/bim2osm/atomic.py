"""Files that are never half written: a crash leaves the old file or the new one."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """`text` into `path` through a temporary file of the same folder (flush, fsync, replace)."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding=encoding) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_bytes(path: Path, data: bytes) -> None:
    """`data` into `path` the same way."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def copy(src: Path, dest: Path) -> None:
    """`shutil.copy2` that replaces `dest` whole."""
    dest = Path(dest)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    shutil.copy2(src, tmp)
    with tmp.open("rb") as f:
        os.fsync(f.fileno())
    os.replace(tmp, dest)
