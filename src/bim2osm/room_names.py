"""One visible room name after integration (2026-11-26).

A room has three names: its id in the editor session (`N01_R12`), the id `board --integrate` gives it in reading
order (`N01_R07`, in `<level>-rooms.json` → `renamed`) and the workbook code of the compile (`1.07`, the space
`1.07-Office-203`). After integration the modeller sees only the final code; the other two stay internal, in a map
written at integration in the session folder and in the integrated copy (`room-names.json`):

    {"session_key": <the session's uid>, "session_created": ..., "integrated": "<when>",
     "levels": {"N01": [{"session": "N01_R12", "integrated": "N01_R07", "code": "1.07", "fp": "<polygon>"}]}}

`fp` is the room's polygon in the session as it was integrated: the editor finds a room's code by its polygon (an
edit may rename an untouched room: a split passes the id to the new piece); a room reshaped or created later has no
final code yet and the editor shows its session id marked as new. `resolve` reads a name in the namespace the caller
names (the integrated copy: integrated ids; the editor session: session ids), always with the final codes and space
names. The map is valid only for the session it was written for (`session_key`); starting the session again removes it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

FILE = "room-names.json"


def fingerprint(room: dict) -> str:
    """The polygon of a session room (outline and holes as the session stores them)."""
    return hashlib.sha1(json.dumps([room["polygon"], room.get("holes") or []]).encode()).hexdigest()[:16]


def build(session: dict, integrated_at: str, renamed: dict[str, dict[str, str]],
          codes: dict[str, dict[str, str]], session_rooms: dict[str, list[dict]]) -> dict:
    """The map of one integration: per level, every integrated room with its session id, integrated id and code.
    `session`: the session file's data (`session_key`); `renamed`: {level: {session id: integrated id}}; `codes`:
    {level: {integrated id: code}}."""
    levels = {}
    for lv, ren in renamed.items():
        recs = {z["name"]: z for z in session_rooms.get(lv, [])}
        levels[lv] = [{"session": sid, "integrated": iid, "code": codes[lv][iid],
                       **({"fp": fingerprint(recs[sid])} if sid in recs else {})} for sid, iid in ren.items()]
    return {"session_key": session_key(session), "session_created": session.get("created"), "integrated": integrated_at,
            "levels": levels}


def write(m: dict, *folders: Path) -> list[Path]:
    out = []
    for d in folders:
        d.mkdir(parents=True, exist_ok=True)
        (d / FILE).write_text(json.dumps(m, indent=1, ensure_ascii=False))
        out.append(d / FILE)
    return out


def read(folder: Path) -> dict | None:
    f = Path(folder) / FILE
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        return None


def entries(m: dict | None) -> list[dict]:
    return [{**e, "level": lv} for lv, es in ((m or {}).get("levels") or {}).items() for e in es]


NAMESPACES = ("integrated", "session")


def resolve(name: str, m: dict | None, namespace: str) -> dict | None:
    """The room a name means: {level, session, integrated, code} or None, by contract and never by guessing. A name is
    read in one namespace the caller names, together with the final codes (a code or a space name `1.07-Office-203`,
    by the code it starts with), which never collide with ids:
    - "integrated": the integrated copy (its configuration, the compile): integrated ids and codes. A session id is
      not a name there (internal, never shown after integration): if it equals another room's integrated id, the
      integrated meaning is the only one; a session-only id is not known (None).
    - "session": the editor session (its labels, the feedback it writes): session ids and codes."""
    from bim2osm.naming import code_of

    if namespace not in NAMESPACES:
        raise ValueError(f"unknown namespace {namespace!r}: one of {', '.join(NAMESPACES)}")
    es, text = entries(m), str(name)
    hit = next((e for e in es if e[namespace] == text), None)
    if hit is None:
        code = code_of(text)
        hit = next((e for e in es if e["code"] == code), None) if code else None
    return {k: hit[k] for k in ("level", "session", "integrated", "code")} if hit else None


def resolver(folder: Path, namespace: str = "integrated", to: str = "integrated"):
    """`name -> the room's name of kind `to``, reading names in `namespace` (`resolve`) with the map of `folder`; a name
    the map does not know (or no map: a project never integrated from the editor, a separate area) comes back as it
    is. `naming.room_resolver` serves the configuration of the integrated copy: integrated ids and codes only."""
    m = read(folder)

    def which(name: str) -> str:
        hit = resolve(name, m, namespace) if m else None
        return hit[to] if hit else name

    return which


def session_key(s: dict) -> str | None:
    """What a session is known by: its `uid` (given when it is created); a session from before, its `created` time."""
    return s.get("uid") or s.get("created")


def labels(m: dict | None, key: str | None, rooms: dict[str, list[dict]], new_text) -> dict[str, str]:
    """What the editor shows for each room of a session that has been integrated: {session id: label}. The final code
    when the room is as it was integrated; a room created or reshaped since, its id marked as new (`new_text(short id)`).
    Empty (the editor shows the session ids, as before) when the session was never integrated or was started again
    after it."""
    if not m or (m.get("session_key") or m.get("session_created")) != key:
        return {}
    out = {}
    for lv, recs in rooms.items():
        known = {e["fp"]: e for e in (m.get("levels") or {}).get(lv, []) if e.get("fp")}
        if not known:
            continue
        for z in recs:  # by polygon, not by id: an edit can pass a room's id to a new piece and rename the room
            if z.get("void") or z.get("outdoor"):
                continue
            e = known.get(fingerprint(z))
            short = z["name"].split("_", 1)[1] if "_" in z["name"] else z["name"]
            out[z["name"]] = e["code"] if e is not None else new_text(short)
    return out
