"""Review page of phase 4 (``review.html``): the rooms drawn wall to wall, read before opening the editor.

Short on purpose: one plan per storey with every room of phase 2 in its place, the few rooms worth a look (numbered on
the plans), and whether all the rooms are there with no gap. Built from the editor session, so page and editor show the
same geometry: ``proposal`` when the editor opens (Close phase 3 or `bim2osm run --from 4`), again when phase 4 is closed."""

from __future__ import annotations

import json
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from bim2osm import review_page as rp
from bim2osm.layout import plans_of
from bim2osm.outline_page import canvas, finish_svg, mark_svg
from bim2osm.package import _project_arg

GAIN_M2, GAIN = 2.0, 0.25   # floor a room takes beyond its own walls: worth a look over both
VERTICAL = "#d7dbe0"


def _poly(r: dict) -> Polygon:
    return Polygon(r["polygon"], r.get("holes") or [])


def _text(s: dict) -> str:
    return f"{s['name']} {s.get('long_name') or ''}".strip()


def match(project, session) -> dict:
    """The rooms of phase 2 against the rooms drawn: {"in": {room id: [labels]}, "missing": [(storey, label)], "together":
    [(storey, [labels], room)]}. A room belongs to the one that holds most of it, at least half; two rooms in one count
    only when the proposal brought them so (a merge of the modeller is a decision)."""
    from bim2osm.rooms import programme_spaces, seeds_of

    holds: dict[str, list] = {}
    missing, together = [], []
    for lv in session.levels:
        ex = tuple(x.upper() for x in {**project.cfg.get("rooms", {}), **project.cfg.get("rooms", {}).get("by_level", {}).get(lv, {})}
                   .get("seed_exclude", []))
        now = [(z["name"], _poly(z)) for z in session.rooms[lv] if not z.get("void")]
        plates = [(k, Polygon(session.plates[k])) for k, p in session.plates0.items() if p["level"] == lv]
        first = [(z["name"], _poly(z)) for z in session.s["start"][lv]]
        start: dict[str, list] = {}
        for s in programme_spaces(project, lv):
            q = Polygon(s["polygon"], s.get("holes") or []).buffer(0)
            if q.area < 0.5 or s["kind"] == "vertical" or (ex and str(s.get("long_name") or "").upper().startswith(ex)):
                continue
            share, name = max(((g.intersection(q).area / q.area, n) for n, g in now + plates), default=(0, None))
            if share < 0.5:
                missing.append((lv, _text(s)))
                continue
            holds.setdefault(name, []).append(_text(s))
            start.setdefault(max(((g.intersection(q).area, n) for n, g in first + plates), default=(0, None))[1], []).append(_text(s))
        if seeds_of(project, lv) == "ifc_spaces":
            born = [set(v) for v in start.values() if len(v) > 1]
            together += [(lv, sorted(set(holds[n]) & b), n) for n, _ in now for b in born if len(set(holds.get(n, [])) & b) > 1]
    return {"in": holds, "missing": missing, "together": together}


def problems(project, session) -> list[tuple[str, dict]]:
    """Why phase 4 cannot be closed with these rooms: [(text key, values)]."""
    m = match(project, session)
    return [("b.p.missing", {"level": lv, "room": x}) for lv, x in m["missing"]] \
        + [("b.p.together", {"level": lv, "rooms": ", ".join(x)}) for lv, x, _ in m["together"]]


def read(project, session) -> dict:
    """Storeys bottom to top with their rooms: name and type as approved in phase 2, area, own height."""
    from bim2osm.naming import programme_lookup
    from bim2osm.rooms import programme_spaces

    cfg = project.cfg
    names = (cfg.get("ifcplan") or {}).get("levels") or {}
    heights = {lv["name"]: lv.get("height") for lv in cfg.get("levels", [])}
    try:
        row_of = programme_lookup(project)
    except (OSError, ValueError):
        row_of = lambda s: (None, _text(s))
    f = plans_of(project.work) / "ifcplan" / "spaces.json"
    raw = json.loads(f.read_text()) if f.exists() else []
    storeys = []
    for lv in session.levels:
        spaces = []
        for s in programme_spaces(project, lv):
            row, _ = row_of(s)
            ducts = [Polygon(d["polygon"]).buffer(0) for d in raw if d.get("absorbed_by") == s["guid"] and d.get("polygon")]
            spaces.append({"poly": Polygon(s["polygon"], s.get("holes") or []).buffer(0), "kind": s["kind"], "ducts": ducts,
                           "name": (row or {}).get("display_name") or _text(s), "type": (row or {}).get("candidate_type") or ""})
        rooms = []
        v = session.out / f"{lv}-verticals.json"  # the lifts have no space of their own: phase 3 says which they are
        notes = {round(_poly(x).area, 1): x.get("source", "") for x in json.loads(v.read_text())["verticals"]} if v.exists() else {}
        for z in session.rooms[lv]:
            if z.get("void"):
                continue
            q = _poly(z)
            # by shape in common, not by floor covered: a large room is drawn over the small ones inside it
            alike = lambda s, q=q: s["poly"].intersection(q).area / s["poly"].union(q).area
            s = max(spaces, key=alike, default=None)
            lift = z["fixed"] and "Lift" in notes.get(round(q.area, 1), "")
            if s is None or lift or alike(s) < 0.05:
                s = None
            h = next((float(r["height"]) for r in cfg.get("room_heights", []) if r["level"] == lv and q.buffer(1e-6).contains(Point(r["at"]))), None)
            rooms.append({"id": z["name"], "poly": q, "fixed": z["fixed"], "space": s, "height": h,
                          "name": s["name"] if s else "Lift" if lift else z["name"].split("_", 1)[-1],
                          "type": s["type"] if s else "Lift" if lift else ""})
        storeys.append({"key": lv, "name": str(names.get(lv, lv)).replace("_", " "), "height": heights.get(lv), "rooms": rooms,
                        "spaces": spaces, "env": Polygon(session.envs[lv]), "cuts": session.air_walls(lv)})
    return {"storeys": storeys}


def look_at(g: dict, t) -> list[dict]:
    """The few rooms worth a look, each with its place and its measure."""
    out = []

    def add(s, at, text, detail):
        p = at.representative_point() if isinstance(at, Polygon) else Point(at)
        out.append({"id": f"S-{len(out) + 1:02d}", "level": s["key"], "at": [p.x, p.y], "kind": t("f22.kind"),
                    "text": f"{s['name']}: {text}", "detail": detail})

    for s in g["storeys"]:
        for h in sorted({r["height"] for r in s["rooms"] if r["height"]}):
            low = [r for r in s["rooms"] if r["height"] == h]
            add(s, max(low, key=lambda r: r["poly"].area)["poly"], t("f22.s.low", rooms=", ".join(r["name"] for r in low), h=f"{h:.2f}"),
                t("f22.s.low_why", h=f"{s['height']:.2f}"))
        for line in s["cuts"]:
            a, b = line[len(line) // 2 - 1], line[len(line) // 2]
            at = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
            own = next((r["name"] for r in s["rooms"] if r["poly"].buffer(1e-3).contains(Point(at))), "")
            add(s, at, t("f22.s.cut", room=own), t("f22.s.cut_why"))
        for sp in s["spaces"]:
            for d in sp["ducts"]:
                r = max(s["rooms"], key=lambda r: r["poly"].intersection(d).area)
                if r["space"] is not sp:
                    add(s, d, t("f22.s.duct", a=f"{d.area:.1f}", now=r["name"], host=sp["name"]), t("f22.s.duct_why"))
        for r in s["rooms"]:
            if r["fixed"] or not r["space"]:
                continue
            # the walls around a room are shared: what counts is the floor beyond them (a wall takes up to 0.35 m)
            more = r["poly"].difference(unary_union([r["space"]["poly"], *r["space"]["ducts"], *[
                d for x in s["spaces"] for d in x["ducts"]]]).buffer(0.35, join_style="mitre")).area
            if more > GAIN_M2 and more > GAIN * r["space"]["poly"].area:
                add(s, r["poly"], t("f22.s.more", room=r["name"], a=f"{r['space']['poly'].area:.1f}", b=f"{r['poly'].area:.1f}"),
                    t("f22.s.more_why", x=f"{more:.1f}"))
    return out


def plan_svg(project, session, s: dict, marks: list[dict], colours: dict, t) -> str:
    """One storey: the rooms wall to wall by type, their number, the air walls, the marks and the types drawn."""
    c = canvas(project, session, s["key"], [s["env"]], bg=0.35)
    pt, u, path = c["pt"], c["u"], c["path"]
    hexa = lambda x: "#" + "".join(f"{round(255 * v):02x}" for v in colours[x]) if x in colours else VERTICAL
    body, labels = [], []
    for r in sorted(s["rooms"], key=lambda r: -r["poly"].area):
        body.append(f'<path d="{path(r["poly"])}" fill="{hexa(r["type"])}" fill-opacity="0.5" fill-rule="evenodd" stroke="#222" '
                    f'stroke-width="{u / 9:.1f}"><title>{rp.esc(r["name"])} · {r["poly"].area:.1f} m²</title></path>')
        core = r["poly"]
        for d in (3.0, 2.0, 1.2, 0.8, 0.4):  # the number stands where the room is widest
            q = r["poly"].buffer(-d)
            if not q.is_empty:
                core = max(getattr(q, "geoms", [q]), key=lambda g: g.area)
                break
        p = core.centroid if core.contains(core.centroid) else core.representative_point()
        word = next((w for w in reversed(r["name"].split()) if any(ch.isdigit() for ch in w)), r["name"][:6])
        wide = (r["poly"].bounds[2] - r["poly"].bounds[0]) / c["k"]
        size = min(1.05 * u, wide / max(len(word), 3) * 1.5)
        x, y = pt(p.x, p.y)
        labels.append(c["label"](x, y + size / 3, word, size, "#111"))
    for line in s["cuts"]:
        d = "M" + "L".join("{:.1f} {:.1f}".format(*pt(*q)) for q in line)
        body.append(f'<path d="{d}" fill="none" stroke="#1f4e8c" stroke-width="{u / 3:.1f}" stroke-dasharray="{u:.1f} {u / 2:.1f}"/>')
    body += [c["ground"], *labels, *[mark_svg(c, m) for m in marks]]
    clip, kinds = c["clip"], sorted({r["type"] for r in s["rooms"] if r["type"]})
    per, step = 6, clip.width / 6.2
    for i, x in enumerate(kinds):
        px, py = clip.x0 + c["pad"] + (i % per) * step, clip.y1 + (1.2 + 2 * (i // per)) * u
        body.append(f'<rect x="{px:.1f}" y="{py - u:.1f}" width="{1.3 * u:.1f}" height="{1.2 * u:.1f}" fill="{hexa(x)}" fill-opacity="0.6" stroke="#222" '
                    f'stroke-width="{u / 12:.1f}"/><text x="{px + 1.8 * u:.1f}" y="{py:.1f}" font-size="{1.1 * u:.1f}">{rp.esc(x)}</text>')
    clip.y1 += 0  # the scale bar stays with the drawing
    out = finish_svg(c, body)
    extra = (1 + 2 * ((len(kinds) - 1) // per + 1)) * u if kinds else 0
    return out.replace(f"{clip.width:.1f} {clip.height:.1f}\"", f"{clip.width:.1f} {clip.height + extra:.1f}\"", 1)


def _brief(project, session, g: dict, qs: list, closed: bool, t) -> dict:
    import yaml

    from bim2osm.board_server import integrated_rooms

    try:
        card = yaml.safe_load(project.layout.card.read_text()) or {}
    except (OSError, ValueError, AttributeError):
        card = {}
    name = (card.get("identity") or {}).get("name") or project.cfg.get("name") or project.root.name
    st, m, checks = g["storeys"], match(project, session), []
    # a room cut in two (an air wall) is still one room of phase 2
    total = sum(len({id(r["space"]) if r["space"] else r["id"] for r in s["rooms"]}) for s in st) + len(session.plates0)

    def check(bad, key, **kw):
        checks.append({"level": "warn" if bad else "ok", "title": t(f"f22.c.{key}"),
                       "text": t(f"f22.c.{key}_{'no' if bad else 'ok'}", **kw)})

    lost = [f"{x} ({lv})" for lv, x in m["missing"]] + [f"{' + '.join(x)} ({lv})" for lv, x, _ in m["together"]]
    check(lost, "all", what=", ".join(lost), n=total)
    gaps = [f"{s['name']} {a:.2f} m²" for s in st
            if (a := s["env"].difference(unary_union([r["poly"] for r in s["rooms"]]).buffer(1e-4)).area) > 0.005]
    check(gaps, "gaps", what=", ".join(gaps))
    n = sum(e["gap_cm"] > 0 for e in integrated_rooms(session)[1])
    check(n, "lines", n=n)
    facts = [[t("f22.f.rooms"), ", ".join(f"{s['name']} {len(s['rooms'])}" for s in st)]]
    if session.plates0:
        facts.append([t("f21.f.apart"), ", ".join(f"{p['name'].replace('_', ' ').capitalize()} ({Polygon(session.plates[k]).area:.0f} m²)"
                                                  for k, p in session.plates0.items())])
    return {"lead": t("f22.lead", name=name, rooms=total), "decide_h": t("f11.b.decide"),
            "decide": [t(f"f22.decide.{i}") for i in (1, 2)], "facts_h": t("f21.facts"), "facts": facts,
            "look_h": t("f11.b.look"), "checks": checks,
            "status": t("f11.b.status", ok=sum(c["level"] == "ok" for c in checks), n=len(checks), questions=len(qs)),
            "next": t("f22.next_closed") if closed else t("f22.next", cmd=f"bim2osm board {_project_arg(project.root)}")}


def write(project, session, rev: Path, closed: bool = False) -> Path:
    """`rev`/review.html from the state of the rooms session."""
    import yaml

    from bim2osm.package import _texts
    from bim2osm.programme import _colors

    t = _texts(project)
    g = read(project, session)
    marks = look_at(g, t)
    reg_f = project.layout.programme_notes.parent / "review-2.2.yaml"
    reg = (yaml.safe_load(reg_f.read_text()) or {}) if reg_f.exists() else {}
    qs, regs = rp.from_registers(reg.get("registers", reg), project.root, t.lang)
    size: dict[str, float] = {}
    for s in g["storeys"]:
        for x in s["spaces"]:
            size[x["type"]] = size.get(x["type"], 0) + x["poly"].area
    colours = _colors(project.cfg, sorted(size, key=size.get, reverse=True))
    figures = [{"svg": plan_svg(project, session, s, [m for m in marks if m["level"] == s["key"]], colours, t),
                "caption": t("f22.plan", name=s["name"], n=len(s["rooms"]))} for s in g["storeys"]]
    data = {"project": project.cfg.get("name") or project.root.name, "gate": "F2.2", "revision": rev.name, "lang": t.lang,
            "phase": t.phase("2.2", short=True), "phase_number": "4",
            "title": f"{project.cfg.get('name') or project.root.name} · {t.phase('2.2')} · {rev.name}",
            "folder": f"{rev.relative_to(project.root).as_posix()}/", "brief": _brief(project, session, g, qs, closed, t),
            "figures": figures, "figures_note": t("f22.legend"), "questions": qs,
            "registers": [{k: m[k] for k in ("id", "kind", "text", "detail")} for m in marks] + regs,
            "registers_key": "look", "notes": [t("f22.small")]}
    return rp.write(rev / "review.html", data)
