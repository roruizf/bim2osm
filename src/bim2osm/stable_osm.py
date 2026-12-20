"""The same project and code give the same OSM, byte for byte.

OpenStudio gives every new object a random handle and keeps the objects in a table hashed by it, so a loop over a
model visits them in another order in every run. Two helpers keep that out of the model: ``by_name`` for the loops
whose order changes the result (the names come from the rooms and the faces, never from a handle), and ``save``, which
writes the model with handles that depend only on what each object is."""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

UUID = re.compile(r"\{[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}")
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "bim2osm/osm")


def by_name(objects) -> list:
    """Model objects in the order of their names."""
    return sorted(objects, key=lambda o: o.nameString())


def stable_text(text: str) -> str:
    """The text of an OSM with its objects sorted by type and identity and every handle replaced by a uuid5 of that
    identity: type + name. An object without a name (or with a random uuid as its name) is told apart by the objects it
    points to and by the fields that point to it (a port list by its zone and the field of the zone), then by its text.
    Only handles and random uuid names are rewritten: a uuid that is data (a feature value) stays as it is."""
    blocks = [b.strip("\n") for b in text.split("\n\n") if b.strip()]
    body = {UUID.search(b).group(): b.split("\n") for b in blocks}  # line 2 of every object is its handle
    kind, named, random_name = {}, {}, set()
    for h, lines in body.items():
        kind[h] = lines[0].split(",", 1)[0].strip()
        name = lines[2].partition("!-")[0].strip().rstrip(",;") if len(lines) > 2 and lines[2].endswith("!- Name") else ""
        if UUID.fullmatch(name):
            random_name.add(h)
        elif name:
            named[h] = f"{kind[h]}|{name}"
    fields = {h: [(k, u) for k, line in enumerate(lines[2:], 2) if not (k == 2 and h in random_name)
                  for u in UUID.findall(line)] for h, lines in body.items()}
    users: dict[str, list] = {h: [] for h in body}
    for h, fs in fields.items():
        for k, u in fs:
            if u in body:
                users[u].append((h, k))
    ident = {h: named.get(h, kind[h]) for h in body}
    distinct = 0
    while len(set(ident.values())) > distinct:  # until no object is told apart any further
        distinct = len(set(ident.values()))
        ident = {h: named.get(h) or kind[h] + "|" + hashlib.sha256(repr(
            (ident[h], [ident.get(u, u) for _, u in fields[h]], sorted((ident[x], k) for x, k in users[h]))).encode()).hexdigest()
            for h in body}
    order = sorted(body, key=lambda h: (kind[h] != "OS:Version", kind[h], ident[h], UUID.sub("", "\n".join(body[h]))))
    new, count = {}, {}
    for h in order:
        n = count[ident[h]] = count.get(ident[h], 0) + 1
        new[h] = "{" + str(uuid.uuid5(NAMESPACE, f"{ident[h]}|{n}")) + "}"
    out = []
    for h in order:
        lines = [UUID.sub(lambda m: new.get(m.group(), m.group()), line) for line in body[h]]
        if h in random_name:  # the random name OpenStudio gave the object
            lines[2] = UUID.sub("{" + str(uuid.uuid5(NAMESPACE, f"name of {new[h]}")) + "}", body[h][2])
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def save(osm, path: Path) -> None:
    """Write ``osm`` to ``path`` (see ``stable_text``) and read it back: every object must still be there."""
    import openstudio

    path.write_text(stable_text(str(osm)))
    loaded = openstudio.model.Model.load(openstudio.path(str(path)))
    if not loaded.is_initialized() or loaded.get().numObjects() != osm.numObjects():
        raise RuntimeError(f"{path}: the model read back is not the model written")
