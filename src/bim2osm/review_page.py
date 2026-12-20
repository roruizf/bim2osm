"""Review page of a gate without editor (F0, F1.1, F2.3, F3.1): ``revisions/r<k>/review.html``.

One template for every such gate, with the structure agreed with the modeller (2026-11-19, from the F1.1 board he
approved before): numbered steps in the header and one Export button.

  Start · results   building context first (a few lines from the sources, apartments or units, views of the
                    model), then the figures (KPIs) and the result tables
  1 Rooms           plan of every storey: rooms filled by type (opacity with a slider) over the drawing, with their
                    name, type and area written inside, north arrow and 10 m scale, unit outlines (apartments), areas
                    without a source space hatched; on the right the list with "approve / change / reject" and a
                    comment per room, filters by type and "only to check"; a click on a room (plan or list) opens its
                    card. Decisions on rooms, recorded for the agent and never computed here: change the type of one or
                    several, same volume, not a room; the discarded IFC spaces on demand (it is a room); a room is missing
                    here (marker in the model frame)
  2 Room types      one row per type: definition, rooms, area, share, and "your call"
  3 Questions       one card per Q-, no option preselected (the recommended one is marked); the export writes an
                    answer only for a question the modeller chose for, and the summary names the unanswered ones
                    (with approve_rest the F2.3 run applies the recommended option to them)
  4 Assumptions     one row per H-, G-, D- and carry item, with "your call"
  5 Send            summary of the answers, general comment, Export feedback (feedback.yaml keyed by IDs) or Copy

Steps without content are left out (F0 has no plans). The page is one self-contained file: data as JSON, inline SVG
and images, no network. Marks survive a reload (browser storage). Style and script: ``review_page.css`` (after the shared ``ui_tokens.css``)/``.js``;
fixed texts: ``ui_strings/<lang>.json`` (bim2osm.i18n; ``feedback.yaml`` does not depend on the language).

``data`` (built by the sub-phase):
    {"project", "gate", "revision", "title", "folder", "lang": "en" (default) | "es",
     "context": {"lines": [str], "source": str, "tables": [table], "images": [{"src": data-uri, "caption"}]},
     "kpis": [[value, label]], "tables": [table],             # table = {"title", "head", "rows", "num": [col]}
     "plans": [{"code", "label", "svg", "legend": [[type, colour]], "frame": {"m_per_pt", "y0_pt"}}],  # frame: drawing
                                        # points -> model metres, x = X * m_per_pt, y = (y0_pt - Y) * m_per_pt
     "excluded": [{"id": ifc guid, "level", "name", "reason", "group", "area"}],   # IFC spaces that are not rooms
     "items": [{"id", "level", "name", "type", "colour", "area", "review": bool, "check", "unit", "fields": [[k, v]]}],
     "types": [{"type", "colour", "definition", "rooms", "net", "share"}],
     "questions": [{"id", "title", "why", "text", "options": [{"key", "label", "consequence"}], "recommended", "image"}],
     "registers": [{"id", "kind", "text", "detail", "image"}],
     "notes": [str],
     "figures": [{"svg", "caption"}], "figures_note": str,      # drawings under the summary (phase 3)
     "registers_key": "assumptions" (default) | "simplifications" | "look",          # the name of the step of the registers
     "viewer": [link from the revision, link from the approved copy]}        # the 3D viewer of the model
"""

from __future__ import annotations

import base64
import html
import json
import re
from itertools import pairwise
from pathlib import Path

from bim2osm.i18n import Texts
from bim2osm.ui_style import css

FONT = "DejaVu Sans,Arial,sans-serif"


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


def data_uri(path: Path) -> str | None:
    path = Path(path)
    if not path.is_file():
        return None
    kind = "png" if path.suffix.lower() == ".png" else "jpeg"
    return f"data:image/{kind};base64," + base64.b64encode(path.read_bytes()).decode()


# ------------------------------------------------------------------------------------------------ plan drawing

def _paths(page, clip, skip_widths=()) -> str:
    """The vector drawings of a plan page inside ``clip`` as SVG paths (minus the stroke widths to skip). The page
    draws them with a constant width on the screen (non-scaling stroke): crisp at any zoom and size of building."""
    out = []
    for g in page.get_drawings():
        w = g.get("width") or 0
        if any(abs(w - s) < 0.01 for s in skip_widths):
            continue
        r = g.get("rect")
        if r is not None and not r.intersects(clip):
            continue
        dd, last = [], None
        for it in g["items"]:
            if it[0] == "l":
                p1, p2 = it[1], it[2]
                if last is None or abs(last.x - p1.x) > 1e-3 or abs(last.y - p1.y) > 1e-3:
                    dd.append(f"M{p1.x:.1f} {p1.y:.1f}")
                dd.append(f"L{p2.x:.1f} {p2.y:.1f}")
                last = p2
            elif it[0] == "re":
                q = it[1]
                dd.append(f"M{q.x0:.1f} {q.y0:.1f}H{q.x1:.1f}V{q.y1:.1f}H{q.x0:.1f}Z")
                last = None
            elif it[0] == "qu":
                q = it[1]
                dd.append("M" + "L".join(f"{p.x:.1f} {p.y:.1f}" for p in (q.ul, q.ur, q.lr, q.ll)) + "Z")
                last = None
            elif it[0] == "c":
                p1, c1, c2, p2 = it[1:5]
                if last is None or abs(last.x - p1.x) > 1e-3 or abs(last.y - p1.y) > 1e-3:
                    dd.append(f"M{p1.x:.1f} {p1.y:.1f}")
                dd.append(f"C{c1.x:.1f} {c1.y:.1f} {c2.x:.1f} {c2.y:.1f} {p2.x:.1f} {p2.y:.1f}")
                last = p2
        if g.get("closePath"):
            dd.append("Z")
        if not dd:
            continue
        col, fil = g.get("color"), g.get("fill")
        cs = "none" if not col else "rgb({},{},{})".format(*(int(255 * v) for v in col))
        fs = "none" if not fil else "rgb({},{},{})".format(*(int(255 * v) for v in fil))
        out.append(f'<path d="{"".join(dd)}" fill="{fs}" stroke="{cs}" stroke-width="{0.7 + 0.5 * min(w, 2.0):.2f}"/>')
    return "".join(out)


def _span(poly, x, y, horizontal: bool, centred: bool = False) -> float:
    """Length of the room across (x, y); ``centred``: of the part that is symmetric about the point."""
    from shapely.geometry import LineString, Point

    big = 1e4
    ln = LineString([(x - big, y), (x + big, y)]) if horizontal else LineString([(x, y - big), (x, y + big)])
    inter = poly.intersection(ln)
    for g in getattr(inter, "geoms", [inter]):
        if g.buffer(1e-6).contains(Point(x, y)):
            if centred:
                a, b, c = (g.bounds[0], g.bounds[2], x) if horizontal else (g.bounds[1], g.bounds[3], y)
                return 2 * min(c - a, b - c)
            return g.length
    return 0.0


def _in_ring(at, ring) -> bool:
    from shapely.geometry import Point, Polygon

    return Polygon(ring).contains(Point(*at))


def room_label(points, x, y, name: str, typ: str, area: float, short: str = "",
               cap: float = 7.5, inside=()) -> tuple[list[str], float]:
    """Lines and font size (pt) that fit the room around its marker; shorter forms for small rooms. Up to 7.5 pt; up
    to ``cap`` (long buildings) only where the text, centred on the marker, also stays clear of the rooms ``inside``."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    poly = Polygon(points).buffer(0)
    wl, hl = _span(poly, x, y, True), _span(poly, x, y, False)
    if cap > 7.5:
        free = poly.difference(unary_union([Polygon(p).buffer(0) for p in inside]))
        cw, ch = _span(free, x, y, True, True), _span(free, x, y, False, True)
    a = f"{area:.0f} m²" if area >= 10 else f"{area:.1f} m²"
    short = short or name[:8]
    forms = [[name, typ, a] if typ.lower() != name.lower() else [name, a], [name, a], [short, a], [short]]
    for lines in forms:
        chars = max(len(t) for t in lines)
        fs = min(7.5, wl * 0.9 / (0.58 * chars), hl * 0.8 / (1.2 * len(lines)))
        if cap > 7.5:
            fs = max(fs, min(cap, cw * 0.9 / (0.58 * chars), ch * 0.8 / (1.2 * len(lines))))
        if fs >= 3.6 or lines is forms[-1]:
            return lines, max(fs, 2.4)
    return forms[-1], 2.4


def plan_svg(page, clip, rooms: list[dict], units: list[dict] | None = None, gaps: list[dict] | None = None,
             north_deg: float | None = None, m_per_pt: float | None = None, skip_widths=(),
             excluded: list[dict] | None = None) -> str:
    """SVG of a storey: the plan drawing, rooms (clickable, labelled inside), unit outlines, gap areas, north, scale.
    rooms: [{"id", "points" (pt), "colour", "review", "at" (pt), "name", "type", "area", "short"}]
    units: [{"points", "label"}]; gaps: [{"id", "points", "label"}]; excluded (hidden until asked for): [{"id",
    "points", "name", "reason"}]. A room may have "parts": [{"points", "name"}]. North, scale, labels and "!" grow with the drawing, so they read in a long building."""
    big = max(1.0, clip.width / 900, clip.height / 700)
    x0, y0, x1, y1 = clip.x0, clip.y0 - 45 * (big - 1), clip.x1, clip.y1 + 45 * (big - 1)
    body = [f'<g class="bg">{_paths(page, clip, skip_widths)}</g><g class="rooms">']
    for r in rooms:
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in r["points"])
        dash = ' stroke="#d40000" stroke-width="1.6" stroke-dasharray="5 3"' if r.get("review") else \
            f' stroke="{r["colour"]}" stroke-width="0.6"'
        tip = f'{r["id"]} · {r["name"]} · {r["type"]} · {r["area"]:.1f} m²'
        body.append(f'<polygon class="rm{" rv" if r.get("review") else ""}" data-id="{esc(r["id"])}" points="{pts}" '
                    f'fill="{r["colour"]}" style="color:{r["colour"]}" fill-opacity="0.55"{dash}><title>{esc(tip)}</title></polygon>')
        for x in r.get("parts") or []:  # a small duct the room absorbed: same colour, selects the room
            pts = " ".join(f"{a:.1f},{b:.1f}" for a, b in x["points"])
            body.append(f'<polygon class="rm part" data-id="{esc(r["id"])}" points="{pts}" fill="{r["colour"]}" '
                        f'style="color:{r["colour"]}" fill-opacity="0.55" stroke="{r["colour"]}" stroke-width="0.6">'
                        f'<title>{esc(r["name"])} + {esc(x["name"])}</title></polygon>')
    body.append('</g><g class="units">')
    for u in units or []:
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in u["points"])
        body.append(f'<polygon points="{pts}" fill="none" stroke="#1d232b" stroke-width="1.4" stroke-dasharray="9 3 2 3"/>')
        xs, ys = [p[0] for p in u["points"]], [p[1] for p in u["points"]]
        body.append(f'<text x="{min(xs) + 4:.1f}" y="{min(ys) + 9:.1f}" font-size="7" font-weight="700" fill="#1d232b" '
                    f'font-family="{FONT}" paint-order="stroke" stroke="#fff" stroke-width="2.2">{esc(u["label"])}</text>')
    for g in gaps or []:
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in g["points"])
        body.append(f'<polygon class="gap" points="{pts}" fill="url(#hatch)" stroke="#c45a00" stroke-width="1.2"/>')
        xs, ys = [p[0] for p in g["points"]], [p[1] for p in g["points"]]
        body.append(f'<text x="{sum(xs) / len(xs):.1f}" y="{sum(ys) / len(ys):.1f}" font-size="5" text-anchor="middle" '
                    f'font-weight="700" fill="#8a3b00" font-family="{FONT}" paint-order="stroke" stroke="#fff" '
                    f'stroke-width="1.8">{esc(g["label"])}</text>')
    body.append('</g><g class="lab">')
    for r in rooms:
        inside = [o["points"] for o in rooms if o is not r and _in_ring(o["at"], r["points"])]
        lines, fs = room_label(r["points"], *r["at"], r["name"], r["type"], r["area"], r.get("short", ""), 7.5 * big, inside)
        x, y = r["at"]
        ty = y - (len(lines) - 1) * fs * 1.15 / 2 + fs * 0.35
        t = "".join(f'<tspan x="{x:.1f}" y="{ty + j * fs * 1.15:.1f}"{" font-weight=\"700\"" if j == 0 else ""}>'
                    f"{esc(s)}</tspan>" for j, s in enumerate(lines))
        body.append(f'<text font-size="{fs:.2f}" text-anchor="middle" font-family="{FONT}" fill="#111" '
                    f'paint-order="stroke" stroke="#fff" stroke-width="{fs * 0.28:.2f}" stroke-linejoin="round">{t}</text>')
        if r.get("review"):
            bx = x + max(len(s) for s in lines) * fs * 0.3 + fs * 0.6
            by = y - len(lines) * fs * 0.55
            rb = max(fs * 0.5, 2.6 * big)
            body.append(f'<circle cx="{bx:.1f}" cy="{by:.1f}" r="{rb:.1f}" fill="#d40000"/><text x="{bx:.1f}" '
                        f'y="{by + rb * 0.6:.1f}" font-size="{rb * 1.6:.1f}" font-weight="700" fill="#fff" '
                        f'text-anchor="middle" font-family="{FONT}">!</text>')
    body.append("</g>")
    if excluded:  # outline only; the wide transparent stroke is the place to click
        body.append('<g class="exc">')
        for e in excluded:
            pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in e["points"])
            body.append(f'<g class="ex" data-x="{esc(e["id"])}"><title>{esc(e["name"])} · {esc(e["reason"])}</title>'
                        f'<polygon class="hit" points="{pts}"/><polygon class="v" points="{pts}"/></g>')
        body.append("</g>")
    if north_deg is not None:
        nx, ny = x1 - 22 * big, y0 + 22 * big
        body.append(f'<g transform="translate({nx:.1f},{ny:.1f}) scale({big:.2f}) rotate({360 - north_deg:.2f})"><circle r="13" fill="#fff" '
                    f'stroke="#333" stroke-width="0.8"/><path d="M0 -11 L4.5 5 L0 2.5 L-4.5 5Z" fill="#333"/>'
                    f'<text y="-6" font-size="6" font-weight="700" text-anchor="middle" fill="#fff" font-family="{FONT}" '
                    f'transform="rotate({north_deg - 360:.2f} 0 -8)">N</text></g>')
    if m_per_pt:
        sx, sy, L = x0 + 12, y1 - 10 * big, 10 / m_per_pt
        body.append(f'<path d="M{sx:.1f} {sy:.1f}h{L:.1f}" stroke="#333" stroke-width="{2 * big:.1f}"/><text x="{sx + L / 2:.1f}" '
                    f'y="{sy - 4 * big:.1f}" font-size="{7 * big:.1f}" text-anchor="middle" font-family="{FONT}">10 m</text>')
    vb = f"{x0:.1f} {y0:.1f} {x1 - x0:.1f} {y1 - y0:.1f}"
    defs = ('<defs><pattern id="hatch" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
            '<rect width="4" height="4" fill="#ffe7cc"/><line x1="0" y1="0" x2="0" y2="4" stroke="#c45a00" stroke-width="1"/>'
            "</pattern></defs>")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" class="plan" viewBox="{vb}" data-vb="{vb}">{defs}'
            f'{"".join(body)}</svg>')


# ------------------------------------------------------------------------------------------------ the page

CSS = css("review_page.css")
JS = (Path(__file__).parent / "review_page.js").read_text(encoding="utf-8")


_LONG_NUM = re.compile(r"[+-]?\d+\.\d{3,}(?:[eE][+-]?\d+)?")


def _two(m: re.Match | str) -> str:
    """One number for a person: 2 decimals (cm, cm², a hundredth of a degree); values below 0.01 keep 3 significant
    digits (an infiltration rate must not read 0.00). Geometry is never rounded: only what a page shows."""
    t = m.group(0) if isinstance(m, re.Match) else m
    v = float(t)
    if v != 0 and abs(v) < 0.01:
        return f"{v:.3g}"
    out = f"{v:.2f}"
    return ("+" + out) if t.startswith("+") else out


def cell(x) -> str:
    """A table cell as shown (2026-11-19, modeller): numbers and lists of numbers to 2 decimals; text is left as
    it is (a sentence may quote a vector or a source value on purpose)."""
    if isinstance(x, bool) or x is None:
        return "" if x is None else str(x)
    if isinstance(x, float):
        return _two(repr(x))
    if isinstance(x, (list, tuple)) and x and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in x):
        return "[" + ", ".join(cell(v) for v in x) + "]"
    s = str(x)
    if re.fullmatch(r"\s*\[?\s*" + _LONG_NUM.pattern + r"(\s*,\s*[+-]?\d+(\.\d+)?(?:[eE][+-]?\d+)?)*\s*\]?\s*", s) \
            or re.fullmatch(r"\s*\[?\s*[+-]?\d+(\.\d+)?(\s*,\s*[+-]?\d+(\.\d+)?)*\s*\]?\s*", s):
        return _LONG_NUM.sub(_two, s)
    return s


def _table(t: dict) -> str:
    num = set(t.get("num", []))
    h = f"<h2>{esc(t['title'])}</h2>" if t.get("title") else ""
    return (h + '<div class="tw"><table><tr>' + "".join(
        f"<th{' class=n' if i in num else ''}>{esc(c)}</th>" for i, c in enumerate(t["head"])) + "</tr>" + "".join(
        "<tr>" + "".join(f'<td{" class=n" if i in num else ""}>{esc(cell(c))}</td>' for i, c in enumerate(r)) + "</tr>"
        for r in t["rows"]) + "</table></div>")


def _json(x) -> str:
    """JSON for a script element."""
    return json.dumps(x, ensure_ascii=False).replace("</", "<\\/")


def _figures(images: list[dict]) -> str:
    return '<div class="ctx">' + "".join(
        f'<figure><img src="{im["src"]}" alt=""><figcaption>{esc(im.get("caption", ""))}</figcaption></figure>'
        for im in images if im.get("src")) + "</div>"


def _brief(b: dict | None) -> str:
    """Opening summary: the building and the phase in a few lines, what to decide, facts, checks with advice."""
    if not b:
        return ""
    ck = "".join(f'<div class="ck {esc(c["level"])}"><b>{esc(c["title"])}</b><span>{esc(c["text"])}</span></div>'
                 for c in b.get("checks", []))
    return ('<div class="brief">'
            f'<p class="lead">{esc(b.get("lead", ""))}</p>'
            '<div class="bcols"><div>'
            f'<h2>{esc(b["decide_h"])}</h2><ol class="dec">' + "".join(f"<li>{esc(x)}</li>" for x in b.get("decide", [])) + "</ol>"
            f'<h2>{esc(b["facts_h"])}</h2><dl class="facts">' + "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in b.get("facts", [])) + "</dl>"
            f'<p class="next">{esc(b.get("next", ""))}</p></div>'
            f'<div><h2>{esc(b["look_h"])} <small>{esc(b.get("status", ""))}</small></h2>{ck}</div>'
            "</div></div>")


def _start(d: dict, t: Texts, go: str) -> str:
    """Start: the building first, then the results."""
    if d.get("summary"):  # phase 1: the summary is the whole step; its tables are support, folded
        return ('<div class="guide">' + d["summary"] + "".join(
            f'<details class="audit"><summary>{esc(x["title"])}</summary>{_table({**x, "title": ""})}</details>'
            for x in d.get("tables", [])) + go + "</div>")
    ctx = d.get("context") or {}
    h = '<div class="guide">' + _brief(d.get("brief"))
    if d.get("figures"):  # drawings of the page itself (phase 3), one under the other, full width
        h += "".join(f'<figure class="drawn"><figcaption>{esc(x["caption"])}</figcaption>{x["svg"]}</figure>' for x in d["figures"])
        h += f'<p class="src">{esc(d.get("figures_note", ""))}</p>'
    if ctx:
        h += f"<h1>{esc(t('building'))}</h1>"
        if ctx.get("lines"):
            h += '<ul class="lines">' + "".join(f"<li>{esc(x)}</li>" for x in ctx["lines"]) + "</ul>"
            if ctx.get("source"):
                h += f'<p class="src">{esc(t("source", source=ctx["source"]))}</p>'
        h += "".join(_table(x) for x in ctx.get("tables", []))
        if ctx.get("images"):
            h += _figures(ctx["images"])
    if not d.get("brief"):  # the summary already gives the figures
        h += f"<h1>{esc(t('results.reading' if ctx else 'results'))}</h1>"
        h += '<div class="kpis">' + "".join(f"<div><b>{esc(cell(v))}</b>{esc(lbl)}</div>" for v, lbl in d.get("kpis", [])) + "</div>"
    h += "".join(_table(x) for x in d.get("tables", []) if not x.get("audit"))
    h += "".join(f'<details class="audit"><summary>{esc(x["title"])}</summary>{_table({**x, "title": ""})}</details>'
                 for x in d.get("tables", []) if x.get("audit"))
    if d.get("images"):  # package images (facades, site, sheets) under the results
        h += _figures(d["images"])
    return h + "".join(f'<p class="src">{esc(n)}</p>' for n in d.get("notes", [])) + go + "</div>"


def _room_item(i: dict, t: Texts) -> str:
    """One room of the list: what it is, what to check, "approve / change / reject" and a comment."""
    rid = esc(i["id"])
    return (f'<div class="it {"needed" if i.get("review") else ""}" data-l="{esc(i["level"])}" data-t="{esc(i["type"])}" '
            f'data-r="{"needed" if i.get("review") else "none"}" data-id="{rid}"><div class="h"><input type="checkbox" class="pk" '
            f'data-p="{rid}" aria-label="{esc(t("pick"))}"><span class="sw" style="background:{i["colour"]}"></span><b>{esc(i["name"])}</b>'
            f'{" <em class=bad>!</em>" if i.get("review") else ""}<span class="a">{esc(i["area"])} m²</span></div>'
            f'<div class="m">{rid} · {esc(i["type"])}{" · " + esc(i["unit"]) if i.get("unit") else ""}</div><div class="tag"></div>'
            + (f'<div class="nt">{esc(t("rooms.check", text=i["check"]))}</div>' if i.get("check") else "")
            + f'<div class="c"><select data-room="{rid}" data-k="r:{rid}"><option value="">{esc(t("act.approve"))}</option>'
              f'<option value="change">{esc(t("act.change"))}</option><option value="reject">{esc(t("act.reject"))}</option></select>'
              f'<input data-c="{rid}" data-k="c:{rid}" placeholder="{esc(t("ph.room"))}"></div></div>')


def _rooms(d: dict, plans: list[dict], t: Texts) -> str:
    """Step 1: the plan of every storey and the list of its rooms."""
    items = d.get("items") or []
    btns = "".join(f'<button class="lv" data-l="{esc(p["code"])}">{esc(p["code"])}<small>{esc(p["label"])}</small></button>'
                   for p in plans)
    svgs = "".join(p["svg"].replace('class="plan"', f'class="plan" data-l="{esc(p["code"])}"', 1) for p in plans)
    legs = "".join(f'<div class="leg" data-l="{esc(p["code"])}">' + "".join(
        f'<span><i style="background:{c}"></i>{esc(x)}</span>' for x, c in p.get("legend", []))
        + f'<span><i class="rvk"></i>{esc(t("legend.check"))}</span>'
        + (f'<span><i class="unk"></i>{esc(t("legend.apartment"))}</span>' if p.get("units") else "")
        + (f'<span><i class="gpk"></i>{esc(t("legend.gap"))}</span>' if p.get("gaps") else "") + "</div>" for p in plans)
    nrv = sum(1 for i in items if i.get("review"))
    foot = (f'<label title="{esc(t("tool.fill_tip"))}">{esc(t("tool.fill"))}<input type="range" id="fill" min="0" max="100" '
            f'step="5" value="55"><output id="fillv"></output></label>')
    if d.get("excluded"):
        foot += f'<label title="{esc(t("tool.excluded_tip"))}"><input type="checkbox" id="exb">{esc(t("tool.excluded", n=len(d["excluded"])))}</label>'
    foot += '<span class="sp"></span>'
    if any(p.get("frame") for p in plans):
        foot += f'<button id="miss" title="{esc(t("tool.missing_tip"))}">{esc(t("tool.missing"))}</button>'
    return ('<section id="s1"><div class="pw"><div class="top">'
            f'<div class="tools">{btns}<button class="fit" id="fit">{esc(t("fit"))}</button></div><div class="foot">{foot}</div></div>'
            f'<div class="stage">{svgs}<div class="msg">{esc(t("tool.placing"))}</div>'
            + (f'<p class="cap">{esc(d["plan_note"])}</p>' if d.get("plan_note") else "") + "</div></div>"
            f'<div class="side"><div class="tabs"><button class="on" data-p="list">{esc(t("tab.rooms"))}</button>'
            f'<button data-p="exc" title="{esc(t("tool.excluded_tip"))}" hidden>{esc(t("tab.excluded"))} (<span id="nx"></span>)</button>'
            f'<button data-p="dec">{esc(t("tab.decisions"))} (<span id="nd">0</span>)</button></div>'
            f'<div class="pane on" data-p="list"><div class="hd"><h2 id="lvh"></h2>{legs}<div class="ctl"><label>'
            f'<input type="checkbox" id="fr"> {esc(t("rooms.only_check", n=nrv))}</label><select id="ft"><option value="">'
            f'{esc(t("rooms.all_types"))}</option>' + "".join(f"<option>{esc(x)}</option>" for x in sorted({i["type"] for i in items}))
            + f'</select><span id="cnt"></span></div></div><div class="list">{"".join(_room_item(i, t) for i in items)}</div></div>'
            '<div class="pane" data-p="exc"><div class="list" id="exl"></div></div>'
            '<div class="pane" data-p="dec"><div class="dl" id="dec"></div></div>'
            f'<div class="note"><b>{esc(t("hint.click"))}</b> {esc(t("hint.rest"))} {esc(t("hint.multi"))}</div>'
            '<div id="card" class="card"></div></div></section>')


def _types(types: list[dict], t: Texts, go: str) -> str:
    mx = max(float(x["share"]) for x in types) or 1
    rows = "".join(
        f'<tr><td><span class="sw" style="background:{x["colour"]}"></span> <b>{esc(x["type"])}</b></td><td>{esc(x["definition"])}</td>'
        f'<td class="n">{esc(x["rooms"])}</td><td class="n">{esc(x["net"])}</td><td class="n"><span class="bar" '
        f'style="width:{60 * float(x["share"]) / mx:.0f}px"></span>{float(x["share"]):.1f} %</td>'
        f'<td><input data-type="{esc(x["type"])}" data-k="t:{esc(x["type"])}" placeholder="{esc(t("ph.type"))}"></td></tr>'
        for x in types)
    head = "".join(f'<th{" class=n" if i in (2, 3, 4) else ""}>{esc(t(k))}</th>' for i, k in enumerate(
        ("types.type", "types.definition", "types.rooms", "types.net", "types.share", "call")))
    return (f'<section id="s2"><div class="guide"><h1>2 · {esc(t("types.title"))}</h1><p>{esc(t("types.intro"))}</p>'
            f'<table><tr>{head}</tr>{rows}</table>{go}</div></section>')


def _questions(qs: list[dict], t: Texts, go: str, n: str = "3") -> str:
    cards = "".join(
        f'<div class="q"><h3>{esc(q["id"])} · {esc(q.get("title", ""))}</h3>'
        + (f'<p class="why">{esc(t("questions.why", text=q["why"]))}</p>' if q.get("why") else "")
        + (f"<p>{esc(q['text'])}</p>" if q.get("text") else "")
        + (f'<img class="ev" src="{q["image"]}" alt="">' if q.get("image") else "")
        # "qa:" (was "q:" while the recommended option was preselected): a choice saved by an older page is not restored
        + "".join(f'<label class="op"><input type="radio" name="{esc(q["id"])}" data-k="qa:{esc(q["id"])}" value="{esc(o["key"])}"> <b>'
                  f'{esc(o["key"])}</b> {esc(o.get("label", ""))}'
                  + (f' <em>{esc(t("questions.recommended"))}</em>' if o["key"] == q.get("recommended") else "")
                  + f'<span class="cons">{esc(o.get("consequence", ""))}</span></label>' for o in q.get("options") or [])
        + f'<input class="qc" data-q="{esc(q["id"])}" data-k="qc:{esc(q["id"])}" placeholder="{esc(t("ph.question"))}"></div>' for q in qs)
    return (f'<section id="s3"><div class="guide"><h1>{n} · {esc(t("questions.title"))}</h1><p>{esc(t("questions.intro"))}</p>'
            f'<div class="qs">{cards}</div>{go}</div></section>')


def _registers(regs: list[dict], t: Texts, go: str, n: str = "4", key: str = "assumptions") -> str:
    rows = "".join(f'<tr><td><b>{esc(r["id"])}</b></td><td>{esc(r.get("kind", ""))}</td><td>{esc(r.get("text", ""))}'
                   + (f'<br><img class="ev" src="{r["image"]}" alt="">' if r.get("image") else "")
                   + f'</td><td>{esc(r.get("detail", ""))}</td><td><input data-h="{esc(r["id"])}" data-k="h:{esc(r["id"])}" '
                   f'placeholder="{esc(t("ph.register"))}"></td></tr>' for r in regs)
    title = t({"simplifications": "simplifications.title", "look": "look.title"}.get(key, "assumptions.title"))
    head = "".join(f"<th>{esc(x)}</th>" for x in ("ID", t("assumptions.kind"), t("assumptions.what"), t("assumptions.detail"), t("call")))
    return (f'<section id="s4"><div class="guide"><h1>{n} · {esc(title)}</h1><table><tr>{head}</tr>{rows}</table>'
            f'{go}</div></section>')


def _send(d: dict, t: Texts, n: str = "5") -> str:
    pv = '<pre id="pv"></pre>'
    if d.get("summary"):  # the file itself is for the agent: folded
        pv = f'<details class="audit"><summary>{esc(t("f0.send.file"))}</summary>{pv}</details>'
    return (f'<section id="s5"><div class="guide{" bld" if d.get("summary") else ""}"><h1>{n} · {esc(t("send.title"))}</h1><p>{esc(t("send.check"))} <b>{esc(t("export"))}</b>. '
            f'{esc(t("send.save"))} <code>{esc(d.get("folder", ""))}feedback.yaml</code>, {esc(t("send.paste"))}</p><p id="sum"></p>'
            f'<div id="decs"></div><p><b>{esc(t("send.general"))}</b></p>'
            f'<input id="general" data-k="general" placeholder="{esc(t("ph.general"))}">'
            f'<p><button class="cta export">{esc(t("send.export"))}</button><button class="cta alt" id="copy">{esc(t("send.copy"))}</button> '
            '<span id="saved" class="src"></span></p>' + pv + '</div></section>')


def _viewer(d: dict, t: Texts) -> str:
    """The button to the 3D viewer of the model (F2.3, F3.1). The page lies in a revision and, approved, also on top of the
    sub-phase: the script takes the link of the place it is opened from."""
    if not d.get("viewer"):
        return ""
    rev, top = d["viewer"]
    return f'<a class="v3d" href="{esc(rev)}" data-top="{esc(top)}" target="_blank" rel="noopener">{esc(t("open_3d"))}</a>'


def render(data: dict) -> str:
    d = data
    t = Texts(d.get("lang") or "en")
    plans, types, qs, regs = d.get("plans") or [], d.get("types") or [], d.get("questions") or [], d.get("registers") or []
    steps = [("s0", "▸", t("step.building" if d.get("summary") else "step.start"))] + [(s, s[1], t(f"step.{k}")) for s, k, on in (
        ("s1", "rooms", plans), ("s2", "types", types), ("s3", "questions", qs), ("s4", "decisions" if d.get("decisions") else d.get("registers_key") or "assumptions", regs or d.get("decisions")), ("s5", "send", True)) if on]
    if d.get("summary") or d.get("figures"):  # no rooms nor types (phases 1 and 3): the steps count 1, 2, 3
        steps = [(s, str(i), x) for i, (s, _, x) in enumerate(steps, 1)]
    num = {s: k for s, k, _ in steps}
    nxt = {a[0]: b for a, b in pairwise(steps)}

    def go(s):
        return (f'<button class="cta" data-go="{nxt[s][0]}">{esc(t("next", step=f"{nxt[s][1]} · {nxt[s][2]}"))}</button>'
                if s in nxt else "")

    head = "".join(f'<button class="st" data-s="{s}"><span class="k">{k}</span>{esc(x)}</button>' for s, k, x in steps)
    secs = [f'<section id="s0">{_start(d, t, go("s0"))}</section>']
    if plans:
        secs.append(_rooms(d, plans, t))
    if types:
        secs.append(_types(types, t, go("s2")))
    if qs:
        secs.append(_questions(qs, t, go("s3"), num["s3"]))
    if d.get("decisions"):
        secs.append(f'<section id="s4"><div class="guide">{d["decisions"]}{go("s4")}</div></section>')
    elif regs:
        secs.append(_registers(regs, t, go("s4"), num["s4"], d.get("registers_key") or "assumptions"))
    secs.append(_send(d, t, num["s5"]))
    page = {k: d.get(k) for k in ("project", "gate", "phase", "phase_number", "revision", "folder", "items", "questions")}
    page["confirm"] = bool(d.get("decisions"))  # phase 1: an empty box confirms the point
    page["types"] = [{"type": x["type"]} for x in types]
    page["excluded"] = d.get("excluded") or []
    page["frames"] = {p["code"]: p["frame"] for p in plans if p.get("frame")}
    return (f'<!doctype html><html lang="{t.lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            f'initial-scale=1"><title>{esc(t("page.title", gate=d.get("phase") or d["gate"], project=d.get("project", "")))}</title><style>{CSS}</style></head>'
            f'<body><header><span class="t" title="{esc(d["title"])}">{esc(d["title"])}</span>{head}<span class="sp"></span>'
            f'{_viewer(d, t)}<button class="main export">{esc(t("export"))}</button></header>{"".join(secs)}'
            f'<script id="data" type="application/json">{_json(page)}</script>'
            f'<script id="strings" type="application/json">{_json(t.script())}</script><script>{JS}</script></body></html>')


def write(path: Path, data: dict) -> Path:
    path.write_text(render(data), encoding="utf-8")
    return path


def from_registers(reg: dict, root: Path | None = None, lang: str = "en") -> tuple[list[dict], list[dict]]:
    """(questions, register rows) from a registers dict. An item with ``image: <path relative to the project>``
    shows that evidence image. The kinds and the words around the references are in ``lang``; the texts are data."""
    t = Texts(lang)
    img = (lambda x: data_uri(Path(root) / x["image"]) if root is not None and x.get("image") else None)
    qs = [{"id": q["id"], "title": q.get("title", ""), "why": q.get("why_we_ask", ""), "text": q.get("context", ""),
           "options": q.get("options") or [], "recommended": q.get("recommended"), "image": img(q)}
          for q in reg.get("questions") or []]
    rows = []
    for g in reg.get("gaps") or []:
        rows.append({"id": g["id"], "kind": t("kind.gap"), "text": g.get("missing", ""),
                     "detail": t("reg.covered_by", x=g.get("covered_by", ""))})
    for h in reg.get("hypotheses") or []:
        rows.append({"id": h["id"], "kind": t("kind.assumption"), "text": h.get("value", ""), "image": img(h),
                     "detail": " · ".join(x for x in (h.get("why"), h.get("retake_at") and t("reg.retaken_at", x=h["retake_at"])) if x)})
    for x in reg.get("decisions") or []:
        rows.append({"id": x["id"], "kind": t("kind.decision"), "text": x.get("decision", ""),
                     "detail": " · ".join(y for y in (x.get("why"), x.get("by") and t("reg.by", x=x["by"])) if y)})
    for c in reg.get("carry") or []:
        rows.append({"id": c["id"], "kind": t("kind.carried"), "text": c.get("note", ""),
                     "detail": t("reg.applies_at", x=c.get("applies_at", ""))})
    for s in reg.get("simplifications") or []:
        rows.append({"id": s["id"], "kind": t("kind.simplification"), "text": s.get("why_here", ""), "detail": s.get("limit", "")})
    return qs, rows


def north_and_scale(cfg: dict, view: dict) -> tuple[float | None, float]:
    """North axis (deg) and metres per pt of a plan view."""
    n = cfg.get("north_axis")
    return (float(n) if n is not None else None), 0.0254 / 72 * float(view.get("scale", 100))

