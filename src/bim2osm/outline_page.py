"""Review page of phase 3 (``review.html``): what the outlines and verticals are, read before opening the editor.

The editor is where this phase is worked; this page says in a few lines what is decided, draws the building cut
vertically (storeys, heights, volumes apart, what goes through), one plan per shape of outline, and lists every
simplification with its measure. It is built from the editor session itself, so page and editor show the same geometry:
``proposal`` after `bim2osm run --from 3` (automatic start), and again when phase 3 is closed."""

from __future__ import annotations

import json
import re
from itertools import pairwise
from pathlib import Path

from shapely.geometry import Polygon

from bim2osm import review_page as rp
from bim2osm.layout import plans_of, schema_of, work_dir
from bim2osm.package import _project_arg

RED, BLUE, VOLUME = "#c62828", "#1f4e8c", "#8a6d1f"
SHOW_M = 0.15  # differences under this are aligned by the program and only counted, never asked


def _poly(r: dict) -> Polygon:
    return Polygon(r["polygon"], r.get("holes") or [])


def _same(a: Polygon, b: Polygon) -> bool:
    return a.intersection(b).area / max(a.union(b).area, 1e-9) > 0.999


def _label(v: dict) -> str:
    m = re.search(r"(?:F1\.1|phase 2) R-\S+ ([^;)]+)", v.get("source", ""))
    return m.group(1).strip() if m else ""


def _stacks(storeys: list[dict]) -> list[dict]:
    """The same stair or lift storey by storey, bottom up: it stands on the one below (IoU > 0.4, so a lift never stacks on
    the stair around it), also when its edges changed or it was drawn by hand (no label)."""
    out: list[dict] = []
    for s in storeys:
        for v in s["verticals"]:
            iou = lambda k, v=v: k["on"][-1][1].intersection(v["poly"]).area / max(k["on"][-1][1].union(v["poly"]).area, 1e-9)
            hit = max((k for k in out if k["on"][-1][0] != s["key"]), default=None, key=iou)
            if hit and iou(hit) > 0.4:
                hit["on"].append((s["key"], v["poly"]))
                hit["label"] = hit["label"] or v["label"]
            else:
                out.append({"label": v["label"], "on": [(s["key"], v["poly"])]})
    return out


def problems(project, session) -> list[tuple[str, dict]]:
    """Why phase 3 cannot be closed with this geometry: [(text key, values)]. Phase 4 could not tile the rooms on it."""
    real = [lv for lv in session.levels if session.base[lv] == lv]
    storeys = [{"key": lv, "verticals": [{"poly": _poly(v), "label": _label(v)} for v in session.rooms[lv] if v["fixed"]]}
               for lv in real]
    out = [("b.p.loose", {"level": lv, "area": f"{_poly(v).area:.1f}"}) for lv in session.levels for v in session.rooms[lv]
           if not v["fixed"] and not v.get("outdoor") and _poly(v).area < 1.0]
    for k in _stacks(storeys):
        on = [real.index(lv) for lv, _ in k["on"]]
        gap = [real[i] for i in range(min(on), max(on)) if i not in on]
        if gap:
            out.append(("b.p.skips", {"what": k["label"] or "V", "levels": ", ".join(gap)}))
    for lv, plates in (project.cfg.get("plates") or {}).items():
        out += [("b.p.height", {"level": lv, "name": p["name"]}) for p in plates if not p.get("height")]
    return out


def read(project, session) -> dict:
    """The geometry of the page: storeys bottom to top, families of equal outlines, stacks of verticals."""
    cfg = project.cfg
    names = (cfg.get("ifcplan") or {}).get("levels") or {}
    heights = {lv["name"]: lv.get("height") for lv in cfg.get("levels", [])}
    schema = json.loads((schema_of(project.work) / "levels.json").read_text())
    A = json.loads((plans_of(work_dir(project.root)) / "levels.json").read_text())
    storeys, volumes = [], []
    for key in session.levels:
        base = session.base[key]
        env = Polygon(session.envs[key])
        if key != base:
            pl = schema["plates"][key]
            volumes.append({"key": key, "base": base, "name": pl["name"].replace("_", " ").capitalize(), "env": env, "height": pl["height"]})
            continue
        storeys.append({"key": key, "name": str(names.get(key, key)).replace("_", " "), "env": env,
                        "height": heights.get(key), "z": schema["z"].get(key), "info": schema["levels"].get(key, {}),
                        "plan_area": Polygon(A[key]["outline"]).area,
                        "verticals": [{"poly": _poly(v), "label": _label(v), "name": v["name"].split("_", 1)[-1],
                                       "note": v.get("source", "")} for v in session.rooms[key] if v["fixed"]],
                        "loose": [_poly(v).area for v in session.rooms[key] if not v["fixed"] and not v.get("void")]})
    for s in storeys:
        s["apart"] = [v for v in volumes if v["base"] == s["key"]]
        s["change"] = (s["env"].area + sum(v["env"].area for v in s["apart"]) - s["plan_area"]) / s["plan_area"]
    families: list[list[dict]] = []
    for s in storeys:
        fam = next((f for f in families if _same(f[0]["env"], s["env"])), None)
        (fam.append(s) if fam else families.append([s]))
    stacks = _stacks(storeys)
    count: dict = {}
    for k in sorted(stacks, key=lambda k: (k["label"], min(p.bounds[0] for _, p in k["on"]))):
        count[k["label"]] = count.get(k["label"], 0) + 1
        k["id"] = f"{k['label'] or 'V'} {count[k['label']]}"
        k["same"] = all(_same(k["on"][0][1], p) for _, p in k["on"])
    return {"storeys": storeys, "volumes": volumes, "families": families, "stacks": stacks}


def simplifications(g: dict, t) -> list[dict]:
    """What the model draws differently from the plan, each with its measure and its place. Under `SHOW_M`: not listed."""
    out = []

    def add(s, at, text, detail):
        out.append({"id": f"S-{len(out) + 1:02d}", "level": s["key"], "at": at, "kind": t("kind.simplification"),
                    "text": f"{s['name']}: {text}", "detail": detail})

    for s in g["storeys"]:
        for j in s["info"].get("jogs_removed") or []:
            if not s["info"].get("envelope_source"):
                add(s, j["at"], t(f"f21.s.{j['kind']}", w=j["width"], d=j["depth"]),
                    t("f21.s.jog_why", area=j["area"], pct=f"{100 * j['area'] / s['plan_area']:.2f}"))
        for v in s["apart"]:
            c = v["env"].representative_point()
            add(s, [c.x, c.y], t("f21.s.apart", name=v["name"], area=f"{v['env'].area:.0f}", h=f"{v['height']:.2f}"),
                t("f21.s.apart_why", h=f"{s['height']:.2f}"))
    by = {s["key"]: s for s in g["storeys"]}
    for k in g["stacks"]:
        groups: list[list] = []
        for lv, p in k["on"]:
            hit = next((x for x in groups if _same(x[0][1], p)), None)
            (hit.append((lv, p)) if hit else groups.append([(lv, p)]))
        groups.sort(key=lambda x: -len(x))
        for x in groups[1:]:
            lv, p = x[0]
            facade = lambda m: any(v["poly"] is m[1] and "to outline" in v["note"] for v in by[m[0]]["verticals"])
            why = "stack_why" if facade(x[0]) and not facade(groups[0][0]) else "stack_plan"
            add(by[lv], [p.bounds[0], p.bounds[3]], t("f21.s.stack", id=k["id"], a=f"{p.area:.1f}",
                                                      b=f"{groups[0][0][1].area:.1f}"), t(f"f21.s.{why}"))
    return out


def canvas(project, session, key: str, shapes: list[Polygon], bg: float = 0.45) -> dict:
    """The plan of a storey as the ground of a drawing: `pt` (plan metres -> page), `path`, `label`, the clip, the unit of
    everything written (it grows with the drawing) and the drawing in grey."""
    import pymupdf

    cfg, f = project.cfg, session.frames[key]
    k, dx, dy = f["k"], f["dx"], f["dy"]
    pt = lambda x, y: ((x - dx) / k, -(y - dy) / k)
    xs = [p for q in shapes for p in (q.bounds[0], q.bounds[2])]
    ys = [p for q in shapes for p in (q.bounds[1], q.bounds[3])]
    (x0, y1), (x1, y0) = pt(min(xs), min(ys)), pt(max(xs), max(ys))
    pad = 0.035 * (x1 - x0)
    clip = pymupdf.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
    page = pymupdf.open(project.root / cfg["pdf"])[int(cfg["views"][key].get("page", 0))]
    path = lambda q: "".join("M" + "L".join("{:.1f} {:.1f}".format(*pt(*c)) for c in r.coords[:-1]) + "Z"
                             for r in [q.exterior, *q.interiors])
    label = lambda x, y, txt, size, col: (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size:.1f}" fill="{col}" text-anchor="middle" font-weight="700" '
        f'stroke="#fff" stroke-width="{size / 5:.1f}" paint-order="stroke">{rp.esc(txt)}</text>')
    return {"k": k, "pt": pt, "clip": clip, "pad": pad, "u": (x1 - x0) / 100, "path": path, "label": label,
            "ground": f'<g class="bg" opacity="{bg}">{rp._paths(page, clip)}</g>'}


def mark_svg(c: dict, m: dict) -> str:
    """A numbered circle of the list under the drawing."""
    (x, y), u = c["pt"](*m["at"]), c["u"]
    return (f'<g><circle cx="{x:.1f}" cy="{y:.1f}" r="{1.5 * u:.1f}" fill="#fff" stroke="{RED}" stroke-width="{u / 4:.1f}"/>'
            f'<text x="{x:.1f}" y="{y + 0.45 * u:.1f}" font-size="{1.2 * u:.1f}" text-anchor="middle" font-weight="700" '
            f'fill="{RED}">{int(m["id"][2:])}</text></g>')


def finish_svg(c: dict, body: list[str]) -> str:
    """The drawing with its scale bar."""
    clip, u, ten = c["clip"], c["u"], 10 / c["k"]
    x = clip.x1 - c["pad"] - ten
    body = [*body, f'<path d="M{x:.1f} {clip.y1 - 0.8 * u:.1f}h{ten:.1f}" stroke="#333" stroke-width="{u / 3:.1f}"/>',
            c["label"](x + ten / 2, clip.y1 - 1.3 * u, "10 m", 1.1 * u, "#333")]
    return (f'<svg class="draw" viewBox="{clip.x0:.1f} {clip.y0:.1f} {clip.width:.1f} {clip.height:.1f}" role="img" '
            f'font-family="{rp.FONT}">{"".join(body)}</svg>')


def plan_svg(project, session, s: dict, marks: list[dict], t) -> str:
    """One storey: the drawing in grey, the outline (red), the volumes apart (ochre), the verticals (blue), the marks."""
    key = s["key"]
    c = canvas(project, session, key, [s["env"], *[v["env"] for v in s["apart"]]])
    pt, u, path, label = (c[x] for x in ("pt", "u", "path", "label"))
    body = [c["ground"]]
    for v in s["apart"]:
        body.append(f'<path d="{path(v["env"])}" fill="{VOLUME}" fill-opacity="0.16" stroke="{VOLUME}" stroke-width="{u / 3:.1f}"/>')
        x, y = pt(*v["env"].representative_point().coords[0])
        body.append(label(x, y - 2.2 * u, f'{v["name"]} · {v["env"].area:.0f} m² · {v["height"]:.2f} m', 1.5 * u, VOLUME))
    body.append(f'<path d="{path(s["env"])}" fill="{RED}" fill-opacity="0.04" stroke="{RED}" stroke-width="{u / 3:.1f}"/>')
    for v in sorted(s["verticals"], key=lambda v: -v["poly"].area):
        body.append(f'<path d="{path(v["poly"])}" fill="{BLUE}" fill-opacity="{0.6 if v["poly"].area < 10 else 0.28}" '
                    f'fill-rule="evenodd" stroke="{BLUE}" stroke-width="{u / 6:.1f}"/>')
    ids = {(lv, round(p.area, 2), round(p.bounds[0], 2)): z["id"] for z in s["stacks"] for lv, p in z["on"]}
    for v in s["verticals"]:
        p = v["poly"]
        name = ids.get((key, round(p.area, 2), round(p.bounds[0], 2)), v["label"])
        x = pt((p.bounds[0] + p.bounds[2]) / 2, 0)[0]
        y = pt(0, (p.bounds[1] + p.bounds[3]) / 2)[1] + 0.4 * u if p.area < 10 else pt(0, p.bounds[1])[1] - 0.5 * u
        body.append(label(x, y, name, 1.1 * u, BLUE))
    body += [mark_svg(c, m) for m in marks]
    return finish_svg(c, body)


def section_svg(g: dict, t) -> str:
    """The building cut lengthwise, to scale: each storey with its height, volumes apart, verticals from floor to floor."""
    st, vols = g["storeys"], g["volumes"]
    xs = [b for q in [s["env"] for s in st] + [v["env"] for v in vols] for b in (q.bounds[0], q.bounds[2])]
    x0, x1 = min(xs), max(xs)
    z0, z1 = min(s["z"] for s in st), max(s["z"] + s["height"] for s in st)
    k, left, right = 10.0, 175, 20
    X = lambda x: left + (x - x0) * k
    Y = lambda z: 24 + (z1 - z) * k
    by, b = {s["key"]: s for s in st}, []
    for s in st:
        a, c = s["env"].bounds[0], s["env"].bounds[2]
        b.append(f'<rect x="{X(a):.0f}" y="{Y(s["z"] + s["height"]):.0f}" width="{(c - a) * k:.0f}" height="{s["height"] * k:.0f}" '
                 f'fill="{RED}" fill-opacity="0.05" stroke="{RED}" stroke-width="1.6"/>')
        y = Y(s["z"] + s["height"] / 2)
        b.append(f'<text x="8" y="{y:.0f}" font-size="14" font-weight="700">{rp.esc(s["name"])}</text>'
                 f'<text x="8" y="{y + 16:.0f}" font-size="12" fill="#555">{s["key"]} · {s["height"]:.2f} m</text>')
    for v in vols:
        s, (a, _, c, _) = by[v["base"]], v["env"].bounds
        c = min(c, s["env"].bounds[0]) if a < s["env"].bounds[0] else c
        a = max(a, s["env"].bounds[2]) if c > s["env"].bounds[2] else a
        b.append(f'<rect x="{X(a):.0f}" y="{Y(s["z"] + v["height"]):.0f}" width="{(c - a) * k:.0f}" height="{v["height"] * k:.0f}" '
                 f'fill="{VOLUME}" fill-opacity="0.2" stroke="{VOLUME}" stroke-width="1.6"/><text x="{X((a + c) / 2):.0f}" '
                 f'y="{Y(s["z"] + v["height"] / 2) + 4:.0f}" font-size="13" font-weight="700" text-anchor="middle" fill="{VOLUME}">'
                 f'{rp.esc(v["name"])} {v["height"]:.2f} m</text>')
    for q in sorted(g["stacks"], key=lambda q: -max(p.area for _, p in q["on"])):
        small = max(p.area for _, p in q["on"]) < 10
        for lv, p in q["on"]:
            s = by[lv]
            b.append(f'<rect x="{X(p.bounds[0]):.0f}" y="{Y(s["z"] + s["height"]):.0f}" width="{(p.bounds[2] - p.bounds[0]) * k:.0f}" '
                     f'height="{s["height"] * k:.0f}" fill="{BLUE}" fill-opacity="{0.6 if small else 0.28}"/>')
        lv, p = q["on"][-1]
        x = (p.bounds[0] + p.bounds[2]) / 2
        y = Y(by[lv]["z"] + by[lv]["height"]) - 6 if not small else Y(by[q["on"][0][0]]["z"]) + 14
        b.append(f'<text x="{X(x):.0f}" y="{y:.0f}" font-size="12" text-anchor="middle" fill="{BLUE}" font-weight="700" '
                 f'stroke="#fff" stroke-width="3" paint-order="stroke">{rp.esc(q["id"])}</text>')
    if any(s["z"] < -0.01 for s in st):
        b.append(f'<path d="M{left - 10} {Y(0):.0f}H{X(x1) + right:.0f}" stroke="#555" stroke-width="1.5" stroke-dasharray="7 4"/>')
    return (f'<svg class="draw" viewBox="0 0 {X(x1) + right:.0f} {Y(z0) + 24:.0f}" role="img" font-family="{rp.FONT}">{"".join(b)}</svg>')


def _brief(project, g: dict, simp: list, qs: list, closed: bool, t) -> dict:
    import yaml

    try:
        card = yaml.safe_load(project.layout.card.read_text()) or {}
    except (OSError, ValueError, AttributeError):
        card = {}
    name = (card.get("identity") or {}).get("name") or project.cfg.get("name") or project.root.name
    st, fams = g["storeys"], g["families"]
    join = lambda ss: ", ".join(s["name"] for s in ss)
    facts = [[t("f21.f.shapes"), "; ".join(f"{join(f)}: {f[0]['env'].area:,.0f} m²" for f in fams)],
             [t("f21.f.heights"), ", ".join(f"{s['name']} {s['height']:.2f} m" for s in st)],
             [t("f21.f.apart"), ", ".join(f"{v['name']} ({v['env'].area:.0f} m², {v['height']:.2f} m)" for v in g["volumes"])
              or t("f21.f.none")],
             [t("f21.f.verticals"), "; ".join(f"{k['id']}: {_span(k, st)}" for k in g["stacks"]) or t("f21.f.none")]]
    checks = []

    def check(bad, key, **kw):
        checks.append({"level": "warn" if bad else "ok", "title": t(f"f21.c.{key}"),
                       "text": t(f"f21.c.{key}_{'no' if bad else 'ok'}", **kw)})

    far = [f"{s['name']} {100 * s['change']:+.1f} %" for s in st if abs(s["change"]) > 0.02]
    check(far, "area", what=", ".join(far), worst=f"{100 * max(abs(s['change']) for s in st):.1f}")
    odd = [k for k in g["stacks"] if not k["same"]]
    check(odd, "stack", what="; ".join(f"{k['id']} ({min(p.area for _, p in k['on']):.1f}-{max(p.area for _, p in k['on']):.1f} m²)"
                                       for k in odd))
    holes = [k["id"] for k in g["stacks"] if _gaps(k, st)]
    check(holes, "through", what=", ".join(holes))
    loose = [f"{s['name']} {a:.1f} m²" for s in st for a in s["loose"] if a < 2.0]
    check(loose, "loose", what=", ".join(loose))
    zs = [s for a, s in pairwise(st) if abs(a["z"] + a["height"] - s["z"]) > 0.005]
    check(zs, "z", what=join(zs))
    cut = _outside_rooms(project, g)
    if cut:
        check(True, "apart", what=", ".join(cut))
    match = _ifc_volumes(project, g)
    if match:
        off = [f"{v} ({100 * iou:.0f} %)" for v, _, iou in match if iou < IFC_VOLUME_IOU]
        check(off, "ifcvol", what=", ".join(off), ok=", ".join(f"{v} = {n} ({100 * iou:.0f} %)" for v, n, iou in match))
    return {"lead": t("f21.lead", name=name, storeys=len(st), shapes=len(fams), verticals=len(g["stacks"])),
            "decide_h": t("f11.b.decide"), "decide": [t(f"f21.decide.{i}") for i in (1, 2, 3)],
            "facts_h": t("f21.facts"), "facts": facts, "look_h": t("f11.b.look"), "checks": checks,
            "status": t("f11.b.status", ok=sum(c["level"] == "ok" for c in checks), n=len(checks), questions=len(qs)),
            "next": t("f21.next_closed") if closed else t("f21.next", cmd=f"bim2osm board {_project_arg(project.root)}")}


def _span(k: dict, st: list[dict]) -> str:
    names = {s["key"]: s["name"] for s in st}
    a, b = names[k["on"][0][0]], names[k["on"][-1][0]]
    return a if a == b else f"{a} – {b}"


def _gaps(k: dict, st: list[dict]) -> bool:
    """A vertical that misses a storey between its lowest and its highest."""
    order = [s["key"] for s in st]
    on = [order.index(lv) for lv, _ in k["on"]]
    return len(on) != max(on) - min(on) + 1


def _outside_rooms(project, g: dict) -> list[str]:
    """Large rooms outside the thermal envelope (phase 2) on a storey without a volume of its own."""
    from bim2osm.naming import approved_programme_rows

    try:
        rows = approved_programme_rows(project)
    except (OSError, ValueError):
        return []
    apart = {v["base"] for v in g["volumes"]}
    return [f"{r.get('display_name') or r['id']} ({float(r['net_area_m2']):.0f} m²)" for r in rows
            if r.get("thermal_envelope") == "outside" and float(r.get("net_area_m2") or 0) > 50
            and r["id"].split("-")[1:2] and r["id"].split("-")[1] not in apart]


IFC_VOLUME_IOU = 0.9  # a volume apart and the IFC object that marks it: the same footprint within this overlap


def _ifc_volumes(project, g: dict) -> list[tuple[str, str, float]]:
    """[(volume apart, IFC object, overlap)]: each volume apart against the IFC objects that are not rooms (a garage volume,
    phase 2 left them out of the programme) of about its size over it, the one it overlaps most (intersection over union).
    A volume no such object marks is not listed."""
    f = plans_of(work_dir(project.root)) / "ifcplan" / "spaces.json"
    if not g["volumes"] or not f.exists():
        return []
    marks = []
    for s in json.loads(f.read_text()):
        if s.get("kind") == "excluded" and len(s.get("polygon") or []) >= 3:
            q = Polygon(s["polygon"]).buffer(0)
            if q.area > 1.0:
                marks.append((s.get("object_type") or " ".join(x for x in (s.get("name"), s.get("long_name")) if x), q))
    out = []
    for v in g["volumes"]:  # an object of about its size over it (not a gross area of the whole storey)
        p = v["env"]
        near = [(p.intersection(q).area / p.union(q).area, n) for n, q in marks
                if q.area <= 2 * p.area and p.intersection(q).area >= 0.5 * min(p.area, q.area)]
        if near:
            iou, name = max(near)
            out.append((v["name"], name.split(":")[0], iou))
    return out


def write(project, session, rev: Path, closed: bool = False) -> Path:
    """`rev`/review.html from the state of the outline session."""
    import yaml

    from bim2osm.package import _texts

    t = _texts(project)
    g = read(project, session)
    simp = simplifications(g, t)
    reg_f = project.layout.programme_notes.parent / "review-2.1.yaml"
    reg = (yaml.safe_load(reg_f.read_text()) or {}) if reg_f.exists() else {}
    qs, regs = rp.from_registers(reg.get("registers", reg), project.root, t.lang)
    figures = [{"svg": section_svg(g, t), "caption": t("f21.section")}]
    for fam in g["families"]:
        s = {**max(fam, key=lambda s: (len(s["apart"]), len(s["verticals"]))), "stacks": g["stacks"]}
        marks = [m for m in simp if m["level"] == s["key"]]
        names = ", ".join(x["name"] for x in fam)
        figures.append({"svg": plan_svg(project, session, s, marks, t), "caption": t(
            "f21.plan" if len(fam) == 1 else "f21.plan_shared", names=names, drawn=s["name"], area=f"{s['env'].area:,.0f}")})
        for x in fam:  # a storey of the family with something of its own is drawn too
            if x["key"] != s["key"] and any(m["level"] == x["key"] for m in simp):
                y = {**x, "stacks": g["stacks"]}
                figures.append({"svg": plan_svg(project, session, y, [m for m in simp if m["level"] == x["key"]], t),
                                "caption": t("f21.plan", names=x["name"], area=f"{x['env'].area:,.0f}")})
    rows = [[s["name"], s["key"], f"{s['height']:.2f}", f"{s['env'].area:,.1f}",
             "; ".join(f"{v['name']} {v['env'].area:,.1f}" for v in s["apart"]), f"{100 * s['change']:+.1f} %",
             ", ".join(sorted(k["id"] for k in g["stacks"] if s["key"] in dict(k["on"])))] for s in g["storeys"]]
    data = {"project": project.cfg.get("name") or project.root.name, "gate": "F2.1", "revision": rev.name, "lang": t.lang,
            "phase": t.phase("2.1", short=True), "phase_number": "3",
            "title": f"{project.cfg.get('name') or project.root.name} · {t.phase('2.1')} · {rev.name}",
            "folder": f"{rev.relative_to(project.root).as_posix()}/", "brief": _brief(project, g, simp, qs, closed, t),
            "figures": figures, "figures_note": t("f21.legend"),
            "tables": [{"title": t("f21.table"), "head": [t(f"f21.table.{x}") for x in (
                "storey", "code", "height", "outline", "apart", "change", "verticals")], "rows": rows, "num": [2, 3, 5]}],
            "questions": qs, "registers": [{k: m[k] for k in ("id", "kind", "text", "detail")} for m in simp] + regs,
            "registers_key": "simplifications", "notes": [t("f21.small", cm=round(100 * SHOW_M))]}
    return rp.write(rev / "review.html", data)
