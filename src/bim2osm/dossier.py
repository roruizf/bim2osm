"""F0 building & project dossier (format approved 2026-11-16). Data and presentation are separate: ``method/F0/dossier.json`` holds every value
with its provenance, ``project_summary.pdf`` is the two-page record of it and ``review.html`` the page to decide.

Sources, all optional except the card: ``method/project-card.yaml`` (identity, location, use, purpose, boundary,
sources, standards, activation, derivation, report_language, notes); ``project.json`` (north axis, weather file);
``work/A/ifcplan/ifcplan.json`` + ``spaces.json`` + ``plans.pdf`` (storeys, IFC spaces, plan thumbnails);
``inputs/inventory.json`` (bim2osm ingest); ``method/F0/dossier.yaml`` written by the agent for what no file holds
(`banner`, `rows: {section: [{label, value, prov, src}]}`, `ideal: {key: {status, note}}`, `open: [{item, state,
who}]`, `next_steps: [..]`). A value nobody gave is *Pending* (someone can resolve it) or *Unknown*, never blank;
section 7 lists every one of them when `open` is not given.

Rendering: dossier v2 (bim2osm.dossier_pdf, 2026-11-18): page 1 summary (can the project start, what
the model is for, what was received, how the model is built with the model state per phase, this gate), then
storeys as received, source candidates, location and climate, sources against the ideal list (with N/A), derivation
and licence, registers, changes since the previous revision. The agent adds `register`, `gate: {open, decided}` and
`changes` to dossier.yaml; `ideal` statuses: received, partial, pending, unknown, na.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

PROV = {"declared": ("#24507a", "#eef4fa", "#9ab6d1"), "read": ("#2f6b3a", "#eff7f0", "#a4c8aa"),
        "measured": ("#5b3f86", "#f4f0fa", "#bfaedb"), "default": ("#666666", "#f5f5f5", "#c5c5c5"),
        "invented": ("#8a5a00", "#fbf5e8", "#dcc38d"), "Pending": ("#a33a1f", "#fcefeb", "#e2a898"),
        "Unknown": ("#ffffff", "#7a2e2e", "#7a2e2e")}
IDEAL = [  # skills/bim2osm/references/phases.md F0 "Ideal information"
    ("brief", "Client brief, purpose, standard"), ("plans", "Plans of every storey"),
    ("sections", "Sections and elevations"), ("site", "Site plan with north; address"),
    ("areas", "Area schedule"), ("functions", "Room / function description"),
    ("openings", "Window / door schedules"), ("specs", "Specifications, construction layers"),
    ("mep", "MEP design"), ("previous", "Previous models"), ("weather", "Weather file")]
STATUSES = ("received", "partial", "pending", "unknown", "na")
NEXT = ["Phase 2 · Read the building: storeys, north and heights; each room with its area and a candidate type.",
        "Phases 3 and 4: outlines, verticals and rooms, corrected by you in the editor.",
        "Phases 5 and 6: openings, shading and zones; then the model is compiled, audited (G1-G11) and delivered."]


def _yaml(path: Path) -> dict:
    import yaml

    try:
        return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        raise SystemExit(f"{path}: not valid YAML" + (f", line {mark.line + 1}, column {mark.column + 1}" if mark else "")
                         + f": {getattr(err, 'problem', None) or err}") from None


def _json(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def _field(card: dict, key: str, default_prov: str = "declared") -> tuple[str, str]:
    """(value, provenance) of a card field given as {value, provenance} or as a plain value."""
    v = card.get(key)
    if isinstance(v, dict):
        val = v.get("value") or v.get("description") or ""
        return str(val), str(v.get("provenance", default_prov)) if val else "Pending"
    return (str(v), default_prov) if v not in (None, "") else ("", "Pending")


def _epw_of_inventory(project) -> str:
    """The weather file received (00-inputs/weather/), when project.json does not name one yet."""
    inv = _json(project.layout.inputs / "inventory.json") or []
    return next((d["file"] for d in inv if d.get("station")), "")


def _row(label: str, value, prov: str, src: str = "") -> dict:
    value = "" if value is None else str(value)
    if not value and prov not in ("Pending", "Unknown"):
        prov = "Pending"
    return {"label": label, "value": value, "prov": prov, "src": src}


def build(project, card_file: Path | None = None) -> dict:
    """dossier.json content from the project files; ``card_file``: the draft of the revision being written."""
    root, cfg = project.root, project.cfg
    card = _yaml(card_file or project.layout.card)
    extra = _yaml(project.layout.dossier_extra)
    ident = card.get("identity", {})
    std = card.get("standards", {}) or {}
    name = ident.get("name") or cfg.get("name") or root.name
    s1 = [_row("Project", f"{name}" + (f" (code {ident['reference_code']})" if ident.get("reference_code") else ""),
               ident.get("provenance", "declared") if ident else "Pending"),
          _row("Client", ident.get("client"), ident.get("provenance", "declared")),
          _row("Modeller · method", "bim2osm skill, six-phase workflow", "default"),
          _row("Report language", *_field(card, "report_language"))]
    s2 = [_row("Purpose", *_field(card, "purpose")),
          _row("Assessment method", std.get("assessment_method"), "declared"),
          _row("Appendix G · floor area", " · ".join(str(x) for x in (std.get("appendix_g"), std.get("floor_area_definition"))
                                                   if x is not None), "declared"),
          _row("Conditioning rule", std.get("conditioning_rule"), "declared"),
          _row("Boundary", *_field(card, "boundary")),
          _row("Optional parts", card.get("activation") and json.dumps(card["activation"], ensure_ascii=False)
               or "from the purpose (phases table) — to confirm", "declared" if card.get("activation") else "default"),
          _row("Deliverable", "OSM of the built, unoccupied building: generic constructions per surface type, no loads, "
               "no HVAC; it runs in EnergyPlus", "default")]
    loc = card.get("location", {}) or {}
    north = cfg.get("north_axis")
    s3 = [_row("Location", (f"{loc.get('description', '')} · {loc['lat']} N, {loc['lon']} E" if loc.get("lat") is not None
                            else loc.get("description")), loc.get("provenance", "declared")),
          _row("North", f"OpenStudio north axis {north:.2f}° — {cfg.get('north_axis_source', '')}" if north is not None
               else "", "measured" if north is not None else "Pending"),
          _row("Climate · weather file", cfg.get("epw") or _epw_of_inventory(project), "read"
               if cfg.get("epw") or _epw_of_inventory(project) else "Pending")]
    from bim2osm.layout import work_dir

    meta = _json(plans_of(work_dir(root)) / "ifcplan" / "ifcplan.json") or {}
    spaces = _json(plans_of(work_dir(root)) / "ifcplan" / "spaces.json") or []
    heights = {lv["name"]: lv.get("height") for lv in cfg.get("levels", [])}
    # ifcplan's default for the top storey (height of the one below) is a proposal, not a measure
    proposed = cfg.get("levels", [{}])[-1].get("name") if "(default" in cfg.get("heights_source", "") else None
    storeys = []
    for code, lv in (meta.get("levels") or {}).items():
        mine = [x for x in spaces if x.get("level") == code and x.get("kind") == "room"]
        storeys.append({"level": code, "storey": lv.get("storey"), "z": lv.get("z"), "height": heights.get(code),
                        "height_default": code == proposed,
                        "outline_m2": lv.get("outline_area"), "rooms": len(mine),
                        "net_m2": round(sum(float(x.get("area") or 0) for x in mine), 1)})
    s4 = [_row("Use", *_field(card, "use")), _row("Stage", *_field(card, "stage"))]
    for k in (4, 1, 2, 3):
        for r in (extra.get("rows") or {}).get(k) or (extra.get("rows") or {}).get(str(k)) or []:
            target = {1: s1, 2: s2, 3: s3, 4: s4}[k]
            target[:] = [x for x in target if x["label"] != r.get("label")] + [_row(r.get("label", ""), r.get("value"),
                                                                                   r.get("prov", "declared"), r.get("src", ""))]
    inv = _json(project.layout.inputs / "inventory.json") or []
    kinds = {d["file"].split("/")[0] for d in inv} | {Path(s.get("path", "")).parts[1] for s in card.get("sources", [])
                                                      if len(Path(s.get("path", "")).parts) > 1}
    ideal, said = [], extra.get("ideal") or {}
    for key, x in said.items():
        if key not in dict(IDEAL) or not isinstance(x, dict) or x.get("status") not in STATUSES:
            raise SystemExit(f"dossier.yaml: ideal.{key}: use the keys {', '.join(dict(IDEAL))}, each with "
                             f"{{status: {'|'.join(STATUSES)}, note}}")
    for key, label in IDEAL:
        given = said.get(key)
        if given:
            ideal.append({"item": label, "status": given.get("status", "pending"), "note": given.get("note", "")})
        elif key == "plans" and kinds & {"ifc", "pdf", "dwg", "dxf"}:
            ideal.append({"item": label, "status": "received", "note": ", ".join(sorted(kinds & {"ifc", "pdf", "dwg", "dxf"}))})
        elif key == "weather" and (cfg.get("epw") or any(d.get("station") for d in inv)):
            epw_in = next((d for d in inv if d.get("station")), {})
            ideal.append({"item": label, "status": "received", "note": cfg.get("epw") or
                          f"{epw_in.get('station')} ({epw_in['file']})"})
        elif key == "brief" and card.get("purpose"):
            ideal.append({"item": label, "status": "partial", "note": "purpose declared in the card"})
        else:
            ideal.append({"item": label, "status": "pending", "note": "not declared yet"})
    deriv = card.get("derivation") or {}
    s6 = [_row(k.replace("_", " ").capitalize(), v if isinstance(v, str) else json.dumps(v, ensure_ascii=False), "declared")
          for k, v in deriv.items()] if deriv else []
    rows = s1 + s2 + s3 + s4 + (s6 or [_row("Derivation and licence", "", "Pending")])
    open_items = extra.get("open") or [{"item": f"{r['label']}", "state": r["prov"].lower(), "who": "—"}
                                       for r in rows if r["prov"] in ("Pending", "Unknown")]
    sources = [f"{s.get('path')} (sha256 {str(s.get('sha256', ''))[:12]}…)" for s in card.get("sources", [])]
    ifc = next((d for d in inv if d["file"].startswith("ifc/")), {})
    epw = next((d for d in inv if d.get("station")), {})
    stat = next((d for d in inv if d.get("ashrae_zone")), {})
    candidates = next((x["candidates"] for x in card.get("sources", []) if isinstance(x, dict) and x.get("candidates")), [])
    v2 = {"name": name, "ifc": ifc, "ifc_files": sum(1 for x in inv if x["file"].startswith("ifc/")),
          "weather": {**epw, **stat}, "location": loc, "card": card,
          "activation": card.get("activation") or {}, "candidates": candidates, "register": extra.get("register") or [],
          "gate": extra.get("gate") or {}, "changes": extra.get("changes") or [], "derivation": deriv,
          "revision": ""}
    return {"v2": v2, "title": f"{name} — Building & project dossier", "date": date.today().isoformat(),
            "subtitle": "Preliminary · state after phase 1 (card)", "banner": extra.get("banner", ""),
            "sections": {"1": s1, "2": s2, "3": s3, "4": s4, "6": s6}, "storeys": storeys,
            "plans": [{"level": s["level"], "caption": f"{s['level']} {s['storey'] or ''} · {s['z']:+.2f}"
                       if s.get("z") is not None else s["level"]} for s in storeys],
            "building": extra.get("building") or {}, "ideal": ideal,
            "ideal_missing": [k for (k, label), i in zip(IDEAL, ideal, strict=True) if k not in said and i["status"] != "received"], "sources": sources, "open": open_items, "next_steps": extra.get("next_steps") or NEXT,
            "notes": card.get("notes", [])}



def _plain(text, noted: bool = False) -> str:
    """A card value as a person reads it: without its note of origin in parentheses at the end ('6A (read: …)'). Only a
    note that begins with a provenance word is one; other parentheses belong to the value, except in the fields without
    a place of their own for the origin (``noted``: the kind of a source, the climate zone)."""
    import re

    words = "" if noted else rf"(?:{'|'.join(x.lower() for x in PROV)})\b"
    return re.sub(rf"\s*\({words}[^()]*(?:\([^()]*\)[^()]*)*\)\s*$", "", str(text or ""), flags=re.IGNORECASE).strip()


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:] if text else ""


SUMMARY = "project_summary.pdf"
ASPECTS = ("site", "form", "use", "openings", "envelope", "shading", "systems", "electrical", "operation")
"""What a modeller needs to know of any building before starting; one the documents do not describe is named, not hidden."""


ENVELOPE = ("inside", "outside", "not_stated")
SYSTEM = ("heated", "cooled", "ventilated", "none", "not_stated")


def conditioning(d: dict, t) -> list[list[str]]:
    """``building.conditioning`` as rows to show: part, envelope, system, what the documents say. Being inside the
    thermal envelope and having a system are two different facts; the final category is set in phase 5."""
    rows = []
    for x in (d.get("building") or {}).get("conditioning") or []:
        if x.get("envelope") not in ENVELOPE or x.get("system") not in SYSTEM:
            raise SystemExit(f"dossier.yaml: building.conditioning: {x.get('part')}: envelope is one of {', '.join(ENVELOPE)}; "
                             f"system one of {', '.join(SYSTEM)}")
        note = str(x.get("note") or "")
        rows.append([str(x["part"]), t(f"f0.cond.{x['envelope']}"), t(f"f0.cond.{x['system']}"),
                     note + (f" ({x['src']})" if x.get("src") else "")])
    return rows


def drawing(root: Path, im: dict) -> bytes:
    """A drawing as received (``file`` under 00-inputs, ``page`` from 1, ``crop`` = x0, y0, x1, y1 as fractions of the
    sheet), as a PNG. It is shown, never measured: reading the plans is phase 2."""
    import pymupdf

    f = root / str(im["file"]).removeprefix(root.name + "/")  # with or without 00-inputs/, as in the card
    if not f.is_file():
        raise SystemExit(f"dossier.yaml: building.images: {im['file']} is not in 00-inputs")
    with pymupdf.open(f) as doc:
        page = doc[int(im.get("page", 1)) - 1]
        r, c = page.rect, im.get("crop") or (0, 0, 1, 1)
        clip = pymupdf.Rect(r.x0 + c[0] * r.width, r.y0 + c[1] * r.height, r.x0 + c[2] * r.width, r.y0 + c[3] * r.height)
        zoom = 2000 / clip.width
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, colorspace=pymupdf.csGRAY)
    pix.gamma_with(2.5)  # thin lines of a large sheet stay visible when it is shown small
    return pix.tobytes("png")


def _bars(b: dict) -> str:
    from html import escape as e

    top = max(v for _, v in b["rows"]) or 1
    return (f'<div class="bars"><p>{e(b.get("title", ""))}</p>' + "".join(
        f'<span>{e(str(k))}</span><i style="width:{100 * v / top:.0f}%"></i><b>{v:,.0f}</b>' for k, v in b["rows"]) + "</div>")


def _building(d: dict, t, inputs: Path) -> str:
    """First step of the phase 1 page: the whole building as the documents describe it, for someone who sees it for the
    first time. The facts come from ``building`` of dossier.yaml; why each aspect matters is the same in every project."""
    from base64 import b64encode
    from html import escape as e

    v, b = d["v2"], d.get("building") or {}
    card = v["card"]
    lead = b.get("lead") or _sentence(_plain(_field(card, "use")[0]))
    h = f'<div class="bld"><h1>{e(v["name"])}</h1><p class="lead">{e(lead)}</p>'
    if b.get("glance"):
        h += '<div class="glance">' + "".join(f"<div><b>{e(str(a))}</b>{e(str(x))}</div>" for a, x in b["glance"]) + "</div>"
    zoom = f' title="{e(t("f0.bld.enlarge"))}" onclick="this.classList.toggle(\'big\')"'
    figs = [(im, "<figure" + (' class="wide"' if im.get("wide") else zoom) + f'><img src="data:image/png;base64,{b64encode(drawing(inputs, im)).decode()}" '
             f'alt="{e(im["caption"])}"><figcaption>{e(im["caption"])}</figcaption></figure>') for im in b.get("images") or []]
    h += "".join(f for im, f in figs if im.get("wide"))
    if b.get("storeys"):
        head = "".join(f'<th{" class=n" if k in ("floor", "area") else ""}>' + e(t(f"f0.bld.st.{k}")) + "</th>"
                       for k in ("name", "floor", "area", "uses"))
        h += f'<h2>{e(t("f0.bld.storeys"))}</h2><table class="sts"><tr>{head}</tr>' + "".join(
            f'<tr><td><b>{e(str(x["name"]))}</b></td><td class="n">{e(str(x.get("floor", "")))}</td>'
            f'<td class="n">{e(str(x.get("area", "")))}</td><td>{e(x.get("uses", ""))}</td></tr>' for x in b["storeys"]) + "</table>"
    rest = [f for im, f in figs if not im.get("wide")]
    if rest:
        h += f'<h2>{e(t("f0.bld.drawings"))} <small>{e(t("f0.bld.enlarge"))}</small></h2><div class="figs">' + "".join(rest) + "</div>"

    given = {a["id"]: a for a in b.get("aspects") or []}
    if set(given) - set(ASPECTS):
        raise SystemExit(f"dossier.yaml: building.aspects: unknown {sorted(set(given) - set(ASPECTS))}; use {', '.join(ASPECTS)}")
    cards = ""
    for k in ASPECTS:
        a = given.get(k)
        body = ("<ul>" + "".join(f"<li>{e(x)}</li>" for x in a.get("facts") or []) + "</ul>" + (_bars(a["bars"]) if a.get("bars") else "")
                if a else f'<p class="none">{e(t("f0.bld.not_described"))}</p>')
        src = f'<p class="src">{e(t("source", source=a["src"]))}</p>' if a and a.get("src") else ""
        cards += (f'<article><h3>{e(t(f"f0.asp.{k}"))}</h3>{body}<p class="mat"><b>{e(t("f0.bld.matters"))}</b> '
                  f'{e(t(f"f0.mat.{k}"))}</p>{src}</article>')
    h += f'<h2>{e(t("f0.bld.aspects"))}</h2><div class="asps">{cards}</div>'
    cond = conditioning(d, t)
    if cond:
        h += (f'<h2>{e(t("f0.cond.title"))}</h2><p class="src">{e(t("f0.cond.intro"))}</p><table class="sts"><tr>'
              + "".join(f"<th>{e(t(f'f0.cond.h.{k}'))}</th>" for k in ("part", "envelope", "system", "note")) + "</tr>"
              + "".join("<tr><td><b>" + "</b></td><td>".join((e(r[0]), e(r[1]))) + f"</td><td>{e(r[2])}</td><td>{e(r[3])}</td></tr>" for r in cond)
              + "</table>")
    return h + f'<h2>{e(t("f0.sum.look"))}</h2><div class="looks">' + "".join(
        f'<div class="ck {k}"><b>{e(a)}</b><span>{e(x)}</span></div>' for k, a, x in notices(d, t)) + "</div></div>"


def _origin(text) -> str:
    """The note of origin a card value carries in parentheses at the end ('6A (read: CLI-01)' -> 'read: CLI-01')."""
    text = str(text or "").strip()
    return text[len(_plain(text, noted=True)):].strip()[1:-1]


def points(d: dict, t) -> list[dict]:
    """The five points the modeller confirms: ``id``, ``title``, ``value``, ``detail``, ``origin``, ``effect``. The page
    asks for them and the summary PDF records them, from this one list."""
    from bim2osm.dossier_pdf import station_km

    v = d["v2"]
    card, loc, wx = v["card"], v["location"], v["weather"]
    files = [x for x in card.get("sources", []) if isinstance(x, dict) and x.get("path")]
    files = [x for x in files if "/weather/" not in str(x["path"])]
    source = next((x for x in files if str(x["path"]).lower().endswith(".ifc")), files[0] if files else {})
    km = station_km(wx, loc)
    station = str(wx.get("station") or "").replace(".AP", " airport").replace(".", " ")
    weather = (t("f0.sum.station", station=station, km=f"{km:.0f}") if station and km is not None else station)
    zone = (card.get("standards") or {}).get("climate_zone")
    zone_txt = _plain(zone, noted=True) or wx.get("ashrae_zone") or ""
    place = f"{loc['lat']:.4f}, {loc['lon']:.4f}" if loc.get("lat") is not None else ""
    purpose, purpose_by = _field(card, "purpose")
    extent, extent_by = _field(card, "boundary")
    rows = [("source", _sentence(_plain(source.get("kind"), noted=True)), Path(source.get("path", "")).name,
             str(source.get("provenance") or "") or _origin(source.get("kind"))),
            ("location", _sentence(_plain(loc.get("description"))), place, str(loc.get("provenance", "declared")) if loc else ""),
            ("weather", weather, t("f0.sum.zone", zone=zone_txt) if zone_txt else "",
             _origin(zone) or (t("f0.sum.from_epw") if station else "")),
            ("purpose", _sentence(_plain(purpose)), "", purpose_by), ("boundary", _sentence(_plain(extent)), "", extent_by)]
    return [{"id": k, "title": t(f"f0.sum.{k}"), "value": a, "detail": b, "origin": c if a or b else "", "effect": t(f"f0.eff.{k}")}
            for k, a, b, c in rows]


def by_default(r: dict) -> bool:
    """A decision nobody took yet: the agent proposes it (``by: default`` or ``agent``)."""
    return r.get("kind") == "decision" and str(r.get("by") or "default").lower().startswith(("default", "agent"))


def _decisions(d: dict, t, regs: list[dict]) -> str:
    """Second step of the phase 1 page: the five points with a box to correct each, then what is already agreed and
    what stays open, with a box to comment."""
    from html import escape as e

    def box(key: str, hint: str, name: str = "") -> str:
        return f'<input data-h="{e(key)}" data-n="{e(name or key)}" data-k="h:{e(key)}" aria-label="{e(name or key)}" placeholder="{e(t(hint))}">'

    h = f'<div class="bld"><h1>{e(t("f0.sum.confirm"))}</h1><p class="lead">{e(t("f0.sum.confirm_intro"))}</p><div class="pts">'
    for p in points(d, t):
        h += (f'<article{"" if p["value"] else " class=open"}><h3>{e(p["title"])}</h3><div><p class="val">{e(p["value"] or t("f0.sum.missing"))}</p>'
              + (f'<p class="det">{e(p["detail"])}</p>' if p["detail"] else "")
              + (f'<p class="src">{e(t("f0.dec.origin", origin=p["origin"]))}</p>' if p["origin"] else "")
              + f'</div><div><p class="mat"><b>{e(t("f0.dec.effect"))}</b> {e(p["effect"])}</p>{box(p["id"], "f0.dec.correct", p["title"])}</div></article>')
    h += "</div>"
    ours = {r["id"] for r in d["v2"]["register"] if by_default(r)}
    decided = [x for x in regs if x["kind"] == t("kind.decision")]
    for title, rows in ((t("f0.dec.agreed"), [x for x in decided if x["id"] not in ours]),
                        (t("f0.dec.default"), [x for x in decided if x["id"] in ours]),
                        (t("f0.sum.look"), [x for x in regs if x not in decided])):
        if rows:
            h += f'<h2>{e(title)}</h2><table class="agr">' + "".join(
                f'<tr><td>{e(x["id"])}</td><td>{e(x["text"])}</td><td>{box(x["id"], "f0.dec.comment")}</td></tr>' for x in rows) + "</table>"
    return h + "</div>"


def notices(d: dict, t) -> list[tuple[str, str, str]]:
    """What needs attention, (level, what, when): the minimum to start, incomplete information, and each open gap with
    when it is settled."""
    from bim2osm.dossier_pdf import checks

    v = d["v2"]
    state = checks(v)
    lacking = [t(f"f0.sum.check.{k}") for k, st in state.items() if st == "no"]
    looks = [("no", t("f0.sum.start_no"), t("f0.sum.start_no_text", what=", ".join(lacking))) if lacking
             else ("ok", t("f0.sum.start_ok"), t("f0.sum.start_ok_text"))]
    if state["location"] == "warn":
        looks.append(("warn", t("f0.sum.start_site"), t("f0.sum.start_site_text")))
    short = [t.same("f0.item.", i["item"]) for i in d["ideal"] if i["status"] in ("partial", "pending", "unknown")]
    if short:
        looks.append(("warn", t("f0.sum.docs"), ", ".join(short) + "."))
    for r in v["register"]:
        if r.get("kind") not in ("gap", "assumption"):
            continue
        n = str(r.get("retake_at") or "").removeprefix("phase ").strip()
        when = (t("f0.sum.gap_phase", phase=f"{t('phase').lower()} {n}") if n.isdigit() else t("f0.sum.gap_later"))
        looks.append(("warn", r.get("text", ""), when))
    return looks


def _review_page(project, d: dict, out: Path) -> Path:
    """review.html of phase 1 (bim2osm.review_page): the building as the documents describe it, the five points to
    confirm, one card per register item (open questions keep their options), Export feedback."""
    from bim2osm import review_page
    from bim2osm.i18n import Texts, language

    t = Texts(language(project.cfg))
    v = d["v2"]
    rev = v.get("revision") or project.layout.rev_name(1)
    qs = [{"id": r["id"], "title": r.get("text", ""), "options": r.get("options") or [], "recommended": r.get("recommended")}
          for r in v["register"] if r.get("kind") == "question"]
    regs = [{"id": r["id"], "kind": t.get(f"kind.{r.get('kind')}", r.get("kind", "")), "text": r.get("text", ""),
             "detail": " · ".join(x for x in (r.get("by") and t("reg.by", x=r["by"]),
                                              r.get("retake_at") and t("reg.retaken_at", x=r["retake_at"])) if x)}
            for r in v["register"] if r.get("kind") != "question"]
    ideal = [[t.same("f0.item.", i["item"]), t.get(f"f0.status.{i['status']}", i["status"]), t.same("f0.note.", i["note"])]
             for i in d["ideal"]]
    levels = [[x["name"], f"{x['elevation_m'] + 0.0:+.2f}"] for x in reversed(v["ifc"].get("storey_levels") or [])]
    tables = [{"title": t("f0.sum.docs_table"), "head": [t(f"f0.ideal.{x}") for x in ("item", "status", "note")], "rows": ideal}]
    if levels:
        tables.append({"title": t("f0.sum.levels_table"), "head": [t("f0.sum.level"), t("f0.storeys.elevation")],
                       "rows": levels, "num": [1]})
    data = {"project": project.cfg.get("name") or project.root.name, "gate": "F0", "revision": rev, "lang": t.lang,
            "phase": t.phase("0", short=True), "phase_number": "1", "title": f"{v['name']} · {t.phase('0')} · {rev}",
            "folder": f"{project.layout.subphase_rel('0')}/revisions/{rev}/",
            "summary": _building(d, t, project.layout.inputs),
            "decisions": _decisions(d, t, regs), "tables": tables, "questions": qs}
    return review_page.write(out / "review.html", data)


from bim2osm.dossier_pdf import render
from bim2osm.layout import phase_file, plans_of


def _draft(lay) -> tuple[Path, Path | None]:
    """(revision to write, card it starts from). A revision nobody answered is written again; one that is approved or
    has the modeller's ``feedback.yaml`` is history: the next one starts from its card."""
    from bim2osm.package import read_state

    last = lay.latest_revision("0")
    card = phase_file(last, "project-card.yaml") if last is not None else lay.card
    if not card.exists():
        card = lay.card
    gate = (read_state(lay).get("gates") or {}).get("F0") or {}
    closed = last is not None and (gate.get("revision") == last.name or (last / "feedback.yaml").exists())
    return (lay.next_revision("0") if last is None or closed else last), (card if card.exists() else None)


def write(project, out_dir: Path | None = None) -> dict:
    """dossier.json (data), review.html (to decide) and project_summary.pdf (the record: bim2osm.dossier_pdf)."""
    lay = project.layout
    rev = card = None
    if lay.v1:
        rev, card = _draft(lay)
    if out_dir:  # a preview: the last revision as it is, nothing delivered
        out = pdf_dir = Path(out_dir)
        rev = None
    elif lay.v1:  # data in the work folder; the pages next to the card draft they read
        out, pdf_dir = lay.open_project_work, rev
    else:
        out = pdf_dir = project.root / "method" / "F0"
    last = rev or (lay.latest_revision("0") if lay.v1 else None)
    pdf_dir.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    d = build(project, card)
    d["v2"]["revision"] = last.name if last is not None else ""
    (out / "dossier.json").write_text(json.dumps(d, indent=1, ensure_ascii=False))
    from bim2osm.i18n import Texts, language

    pages = render(d, pdf_dir / SUMMARY, project.layout.inputs, Texts(language(project.cfg)))
    if rev is not None:  # the name of the summary until 2026-12-15, in a candidate written again
        (rev / "dossier.pdf").unlink(missing_ok=True)
    _review_page(project, d, pdf_dir)
    if rev is not None:
        from bim2osm.package import deliver

        if not phase_file(rev, "project-card.yaml").exists() and card is not None:
            import shutil

            shutil.copy2(card, rev / "project-card.yaml")
        look = ["review.html (open it in a browser: the building, decisions, Export feedback)", SUMMARY]
        if phase_file(rev, "project-card.yaml").exists():
            look.append(phase_file(rev, "project-card.yaml").relative_to(rev).as_posix())
        questions = []
        for q in (r for r in d["v2"]["register"] if r.get("kind") == "question"):
            rec = next((o for o in q.get("options") or [] if o.get("key") == q.get("recommended")), {})
            questions.append(f"**{q['id']}** {q.get('text', '')} Rec: {rec.get('key', '?')} {rec.get('label', '')}".strip())
        deliver(project.root, "0", rev, [f"project summary: {pages} page(s); values marked Pending are what the card lacks"],
                look, questions)
    warn = []
    if pages > 2:
        warn.append(f"the summary has {pages} pages instead of 2: shorten the questions and gaps to one line each, and the facts of building.aspects")
    if lay.v2 and d["ideal_missing"]:
        warn.append(f"dossier.yaml gives no status in ideal for {', '.join(d['ideal_missing'])}: the page uses what the inventory shows, "
                    "and says 'not received' for the rest")
    if lay.v2 and not (d["building"].get("conditioning")):
        warn.append("dossier.yaml has no building.conditioning: say which parts are inside the thermal envelope and which system they "
                    "have, or phase 2 starts without that clue")
    if lay.v2 and rev is not None:
        warn += [f"to close the phase: {x}" for x in blockers(project, rev)]
    return {"json": out / "dossier.json", "pdf": pdf_dir / SUMMARY, "pages": pages, "dossier": d, "warnings": warn}


def seal(root: Path, rev: Path, date: str) -> bool:
    """On approval of phase 1: the summary of the revision says that it is approved, and when. The data are those of the
    delivery (dossier.json), so the PDF records what the modeller saw. False when the revision has no summary."""
    from bim2osm.dossier_pdf import render
    from bim2osm.extract import Project
    from bim2osm.i18n import Texts, language

    project = Project.load(root)
    d = _json(project.layout.open_project_work / "dossier.json")
    if not (rev / SUMMARY).exists() or not d or d["v2"].get("revision") != rev.name:
        return False
    given = {x.get("id"): x.get("choice") for x in _yaml(rev / "feedback.yaml").get("items") or [] if isinstance(x, dict)}
    render({**d, "approved": date, "answers": given}, rev / SUMMARY, project.layout.inputs, Texts(language(project.cfg)))
    return True


POINTS = ("source", "location", "weather", "purpose", "boundary")


def _source_files(card: dict) -> list[str]:
    """Building sources of the card (not the weather file), as project-relative paths."""
    return [str(x["path"]) for x in card.get("sources") or [] if isinstance(x, dict) and x.get("path") and "/weather/" not in str(x["path"])]


def blockers(project, rev: Path, with_corrections: bool = False) -> list[str]:
    """Why phase 1 cannot be closed with this revision (format 2), each with what to do; empty when it can."""
    from bim2osm.dossier_pdf import checks
    from bim2osm.i18n import Texts

    lay = project.layout
    card_file = phase_file(rev, "project-card.yaml")
    if not card_file.exists():
        return [f"{rev.name} has no project-card.yaml: write the card, then bim2osm run <project> --from 1"]
    if not (rev / SUMMARY).exists():
        return [f"{rev.name} has no {SUMMARY}: run bim2osm run <project> --from 1, so that the modeller sees what is approved"]
    d = build(project, card_file)
    card, inv = d["v2"]["card"], _json(lay.inputs / "inventory.json") or []
    out = []
    what = {"plans": "no building model (IFC) was received; projects without one are not supported yet (docs/reference/roadmap.md)",
            "scale": "the building model has no length unit, so its scale is unknown",
            "location": "the card has no location with latitude and longitude"}
    out += [what[k] for k, state in checks(d["v2"]).items() if state == "no"]
    for p in points(d, Texts("en")):
        if not p["value"]:
            out.append(f"{p['title']}: no value in the card")
        elif p["origin"] in ("", "None", "Pending"):
            out.append(f"{p['title']}: the card does not say where the value comes from (provenance)")
    received = {x["file"] for x in inv}  # what ingest could measure; any other input is checked on disk
    sources = _source_files(card)
    for x in sources:
        rel = x.removeprefix(lay.inputs.name + "/")
        if rel not in received and not (lay.inputs / rel).is_file():
            out.append(f"Source: {x} is not among the files received (bim2osm ingest)")
    models = [x for x in received if x.startswith("ifc/")]
    used = [c for c in (d["v2"]["candidates"] or []) if c.get("used")]
    if len(models) > 1 and len([x for x in sources if x.lower().endswith(".ifc")]) != 1 and len(used) != 1:
        out.append(f"Source: {len(models)} building models were received and the card does not say which one is used (candidates of the source, used: true)")
    if (card.get("activation") or {}).get("room_to_space"):
        out.append("activation.room_to_space is on, and that block is not built yet: switch it off to go on with 1 room = 1 space")
    from bim2osm.package import feedback_problems

    return out + feedback_problems(
        rev, [r for r in d["v2"]["register"] if r.get("kind") == "question"], with_corrections, lambda x: x.get("id") in POINTS,
        "correct the card in a new revision (bim2osm run <project> --from 1 opens it), show it to the modeller, and approve that one")


def hand_over(project, rev: Path) -> list[str]:
    """What phase 1 decided, written in project.json for the next phases: the source, the weather file, the location and
    the optional blocks. Returns one line per value that changed."""
    from bim2osm import atomic

    lay, cfg = project.layout, project.cfg
    card = _yaml(phase_file(rev, "project-card.yaml"))
    done = []

    def put(block: dict, key: str, value, name: str):
        if value is not None and block.get(key) != value:
            done.append(f"{name}: {value}" + (f" (was {block[key]})" if key in block else ""))
            block[key] = value

    ifc = next((x for x in _source_files(card) if x.lower().endswith(".ifc")), None)
    if ifc:
        block = cfg.setdefault("ifcplan", {})
        if block.get("ifc") not in (None, ifc) and len(block) > 1:
            done.append("WARNING the other ifcplan values were set for the previous source: check them in phase 2")
        put(block, "ifc", ifc, "ifcplan.ifc")
    epw = next((str(x["path"]) for x in card.get("sources") or [] if isinstance(x, dict) and str(x.get("path", "")).lower().endswith(".epw")), None)
    received = _epw_of_inventory(project)
    put(cfg, "epw", epw or (f"{lay.inputs.name}/{received}" if received else None), "epw")
    loc = card.get("location") or {}
    for key, value in (("lat", loc.get("lat")), ("lon", loc.get("lon")), ("address", loc.get("description"))):
        put(cfg.setdefault("site", {}), key, value, f"site.{key}")
    for key in ("room_to_space", "openings_shading", "zones"):
        put(cfg.setdefault("activation", {}), key, (card.get("activation") or {}).get(key), f"activation.{key}")
    if done:
        atomic.write_text(lay.config, json.dumps(cfg, indent=1, ensure_ascii=False) + "\n")
    return done
