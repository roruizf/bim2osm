"""Timing log and project status.

``bim2osm run`` and ``bim2osm board`` append one JSON line per execution to ``<project>/work/timing.jsonl``
(command, start, end, seconds; the editor adds the steps made and the modeller's active seconds of that
serve). ``bim2osm status <project>`` prints the gates of ``method/state.yaml`` and the last times:

    F0 ok · F1.1 ok (r5) · F2.1 ok · F2.2 ok · F2.3 ok · F2.4 ok · F3 ok | last run 5 min 19 s (2026-11-17 22:51)
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

ORDER = ["F0", "F1.1", "F1.2", "F2.1", "F2.2", "F2.3", "F2.4", "F3", "F3.1", "F3.2", "F3.3"]
SHORT = {"approved": "ok", "approved-with-corrections": "ok", "rework-required": "rework"}


def record(root: Path, command: str, start: float, end: float, **extra) -> None:
    """Append one line to work/timing.jsonl (never fails the command it times)."""
    try:
        from bim2osm.layout import Layout

        path = Layout(root).timing_jsonl
        path.parent.mkdir(parents=True, exist_ok=True)
        line = {"command": command, "start": datetime.fromtimestamp(start).isoformat(timespec="seconds"),
                "end": datetime.fromtimestamp(end).isoformat(timespec="seconds"), "seconds": round(end - start, 1),
                **extra}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_timing(root: Path) -> list[dict]:
    from bim2osm.layout import Layout

    path = Layout(root).timing_jsonl
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def read_gates(root: Path) -> tuple[dict, str | None]:
    """`gates` of method/state.yaml. A state.yaml that is not valid YAML (written by hand) is not fatal: the `gates`
    block is read alone (aliases to other blocks become null) and the error is returned as a note."""
    import yaml

    from bim2osm.layout import Layout, state_from_disk

    path = Layout(root).state
    if not path.exists():
        return {}, f"no {path.relative_to(Path(root)).as_posix()}"
    text = path.read_text(encoding="utf-8")
    try:
        return state_from_disk(yaml.safe_load(text) or {}).get("gates") or {}, None
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        note = f"state.yaml is not valid YAML (line {mark.line + 1})" if mark else "state.yaml is not valid YAML"
    m = re.search(r"^gates:\n((?:[ \t]+.*\n|\n)*)", text + "\n", re.MULTILINE)
    if not m:
        return {}, note + "; no gates block"
    block = re.sub(r"\*\w+", "null", "gates:\n" + m.group(1))
    try:
        return state_from_disk(yaml.safe_load(block) or {}).get("gates") or {}, note + "; gates read alone"
    except yaml.YAMLError:
        return {}, note + "; gates block unreadable"


def _duration(seconds: float) -> str:
    m, s = divmod(round(seconds), 60)
    return f"{m} min {s} s" if m else f"{s} s"


def line(root: Path) -> tuple[str, list[str]]:
    """The status line and notes."""
    gates, note = read_gates(root)
    parts = []
    for key in sorted((k for k in gates if "/" not in str(k)), key=lambda k: (ORDER.index(k) if k in ORDER else 99, k)):
        g = gates[key] or {}
        disp = str(g.get("disposition", "?"))
        word = SHORT.get(disp, "off" if disp.startswith("not activated") else disp.split(" ")[0])
        parts.append(f"{key} {word}" + (f" ({g['revision']})" if g.get("revision") else ""))
    times = read_timing(root)
    runs = [t for t in times if t.get("command") == "run"]
    tail = ""
    if runs:
        last = runs[-1]
        tail = f" | last run {_duration(last['seconds'])} ({last['end'][:16].replace('T', ' ')})"
    boards = [t for t in times if t.get("command") == "board"]
    if boards:
        b = boards[-1]
        tail += (f" | last editor {_duration(b['seconds'])} open, {b.get('steps', 0)} steps, "
                 f"active {_duration(b.get('active_seconds', 0))} ({b['end'][:16].replace('T', ' ')})")
    notes = [note] if note else []
    return (" · ".join(parts) or "no gates") + tail, notes
