"""project_summary.pdf of phase 1 (2026-12-15): the record of what the project starts from, two A4 pages.

Page 1: the building, the five points the modeller confirms and their origin, what stays open, and whether it is approved. Page 2: the
building in detail, what is agreed and the documents received. Nothing is asked here: decisions are
taken in review.html, with the same data. Drawn with PyMuPDF (``insert_htmlbox`` + vector shapes), no browser.
"""

from __future__ import annotations

import html
from pathlib import Path

ACC, SOFT, LINE, WARN = (0.08, 0.34, 0.42), (0.93, 0.96, 0.97), (0.82, 0.84, 0.85), (0.82, 0.54, 0.0)
M = 40
CSS = """* {font-family: sans-serif; color:#1d282e} p{margin:0} .s{color:#5a686f}
td,th{vertical-align:top;padding:3px 6px 3px 0;text-align:left} th{color:#5a686f;font-weight:normal}
table{border-collapse:collapse;width:100%} tr{border-bottom:1px solid #e3e7e9}"""


def e(x) -> str:
    return html.escape("" if x is None else str(x))


class Doc:
    """A4 pages with a cursor."""

    def __init__(self, foot: str):
        import pymupdf

        self.pymupdf, self.doc, self.foot = pymupdf, pymupdf.open(), foot
        self.W, self.H = pymupdf.paper_rect("a4").br
        self.new_page()

    def new_page(self):
        self.page, self.y = self.doc.new_page(width=self.W, height=self.H), M

    def box(self, r, body: str, size: float) -> float:
        """Write HTML in ``r``; the height used, or -1 when it does not fit (nothing is written then)."""
        spare, _ = self.page.insert_htmlbox(self.pymupdf.Rect(r), f'<div style="font-size:{size}pt">{body}</div>', css=CSS, scale_low=1)
        return -1 if spare < 0 else r[3] - r[1] - spare

    def flow(self, body: str, size: float = 8.5, gap: float = 8):
        """A block from the cursor; on a new page when it does not fit, shrunk when it is longer than a page."""
        bottom = self.H - M - 12
        used = self.box((M, self.y, self.W - M, bottom), body, size) if bottom - self.y > 12 else -1
        if used < 0:
            self.new_page()
            used = self.box((M, self.y, self.W - M, bottom), body, size)
            if used < 0:
                self.page.insert_htmlbox(self.pymupdf.Rect(M, self.y, self.W - M, bottom), body, css=CSS)
                used = bottom - self.y
        self.y += used + gap

    def section(self, title: str, body: str, size: float = 8.5):
        self.flow(f'<p style="font-size:11pt;margin-bottom:4px"><b>{e(title)}</b></p>{body}', size, 11)

    def save(self, pdf: Path) -> int:
        n = len(self.doc)
        for i, pg in enumerate(self.doc, 1):
            pg.insert_htmlbox(self.pymupdf.Rect(M, self.H - M + 4, self.W - M, self.H - M + 18),
                              f'<p class="s" style="font-size:7pt">{e(self.foot)} · {i} / {n}</p>', css=CSS)
        self.doc.subset_fonts()
        self.doc.save(str(pdf), garbage=4, deflate=True)
        return n


def station_km(wx: dict, loc: dict) -> float | None:
    """Distance from the weather station to the site, km; None when either has no coordinates."""
    import math

    if loc.get("lat") is None or wx.get("lat") is None:
        return None
    k = math.cos(math.radians(loc["lat"]))
    return 6371 * math.hypot(math.radians(wx["lat"] - loc["lat"]), math.radians(wx["lon"] - loc["lon"]) * k)


def checks(v: dict) -> dict[str, str]:
    """The phase 1 minimum to start (phases.md, phase 1), each ``ok``, ``warn`` or ``no``: plans of every storey, a
    recoverable scale, the location (``warn``: another place than the site of the building model)."""
    ifc, loc = v["ifc"], v["location"]
    site = ifc.get("site") or {}
    far = loc.get("lat") is not None and site.get("lat") is not None and (
        abs(site["lat"] - loc["lat"]) > 0.01 or abs(site["lon"] - loc["lon"]) > 0.01)
    return {"plans": "ok" if ifc else "no", "scale": "ok" if ifc.get("unit") else "no",
            "location": "no" if loc.get("lat") is None else "warn" if far else "ok"}


def _strip(D: Doc, t):
    """The six phases in one line, the first one marked."""
    w, h = (D.W - 2 * M - 5 * 4) / 6, 30
    for i in range(6):
        x = M + i * (w + 4)
        D.page.draw_rect(D.pymupdf.Rect(x, D.y, x + w, D.y + h), color=None, fill=ACC if i == 0 else SOFT)
        col = "#ffffff" if i == 0 else "#5a686f"
        D.box((x + 5, D.y + 4, x + w - 3, D.y + h), f'<p style="color:{col}">{i + 1} {e(t(f"f0.pdf.ph.{i + 1}"))}</p>', 7)
    D.y += h + 2
    D.flow(f'<p style="color:#14566b">▲ {e(t("f0.pdf.here"))}</p>', 7, 8)


def _image(D: Doc, png: bytes, scale: float = 1):
    pix = D.pymupdf.Pixmap(png)
    w = (D.W - 2 * M) * scale
    h = w * pix.height / pix.width
    D.page.insert_image(D.pymupdf.Rect(M, D.y, M + w, D.y + h), stream=png)
    D.y += h + 4


def page1(D: Doc, d: dict, inputs: Path, t, scale: float = 1):
    from bim2osm.dossier import _field, _plain, _sentence, drawing, notices, points

    v, b = d["v2"], d.get("building") or {}
    rev, ok = v.get("revision") or "", d.get("approved")
    D.flow(f'<p style="font-size:17pt"><b>{e(v["name"])}</b></p><p class="s">{e(t("f0.pdf.title"))} · {e(t.phase("0"))}'
           + (f" · {e(rev)}" if rev else "") + "</p>", 9, 5)
    state = t("f0.pdf.approved", date=ok) if ok else t("f0.pdf.proposed")
    y = D.y
    D.page.draw_rect(D.pymupdf.Rect(M, y, M + 3, y + 25), color=None, fill=ACC if ok else WARN)
    D.box((M + 9, y, D.W - M, y + 28), f'<p><b>{e(state)}</b></p><p class="s">{e(t("f0.pdf.use"))}</p>', 8.5)
    D.y = y + 34
    if d.get("banner"):
        D.flow(f'<p>{e(d["banner"])}</p>')
    _strip(D, t)
    D.flow(f'<p>{e(b.get("lead") or _sentence(_plain(_field(v["card"], "use")[0])))}</p>', 10, 8)
    if b.get("glance"):
        w = 100 / len(b["glance"])
        D.flow('<table><tr style="border:0">' + "".join(f'<td width="{w:.0f}%"><b style="font-size:10pt;white-space:nowrap">{e(a)}</b><br><span class="s">{e(x)}</span></td>'
                                                         for a, x in b["glance"]) + "</tr></table>", 7.5, 6)
    main = next((im for im in b.get("images") or [] if im.get("wide")), None)
    if main:
        _image(D, drawing(inputs, main), scale)
        D.flow(f'<p class="s">{e(main["caption"])}</p>', 7.5, 12)
    rows = "".join(f'<tr><td width="15%"><b>{e(p["title"])}</b></td><td width="50%">{e(p["value"] or t("f0.sum.missing"))}'
                   + (f'<br><span class="s">{e(p["detail"])}</span>' if p["detail"] else "")
                   + f'</td><td class="s">{e(p["origin"])}</td></tr>' for p in points(d, t))
    D.section(t("f0.pdf.points"), f'<table><tr><th>{e(t("f0.pdf.point"))}</th><th>{e(t("f0.pdf.value"))}</th><th>{e(t("f0.pdf.origin"))}</th></tr>'
              f"{rows}</table>")
    left = [(a, x) for k, a, x in notices(d, t) if k != "ok"]
    for q in (r for r in v["register"] if r.get("kind") == "question"):
        key = (d.get("answers") or {}).get(q["id"]) or q.get("recommended")
        label = next((o.get("label", "") for o in q.get("options") or [] if o.get("key") == key), "")
        left.insert(0, (q.get("text", ""), t("f0.pdf.answered" if ok else "f0.pdf.question", label=label or "-")))
    if left:
        D.section(t("f0.sum.look"), "<table>" + "".join(
            f'<tr><td width="58%">{e(a)}</td><td class="s">{e(x)}</td></tr>' for a, x in left) + "</table>", 7.8)
    D.flow(f'<p>{e(t("f0.pdf.next"))}</p>')


def page2(D: Doc, d: dict, t, full: bool = True):
    from bim2osm.dossier import ASPECTS, _sentence, by_default, conditioning

    v, b = d["v2"], d.get("building") or {}
    given = {a["id"]: a for a in b.get("aspects") or []}
    D.new_page()
    D.section(t("f0.pdf.building"), "<table>" + "".join(
        f'<tr><td width="19%"><b>{e(t(f"f0.asp.{k}"))}</b></td><td>'
        + (e(". ".join(str(x).rstrip(".") for x in given[k].get("facts") or [])) + "." if k in given
           else f'<span class="s">{e(t("f0.bld.not_described"))}</span>') + "</td></tr>" for k in ASPECTS) + "</table>", 7.8)
    cond = conditioning(d, t)
    if cond:
        D.section(t("f0.cond.title"), "<table>" + "".join(
            f'<tr><td width="27%"><b>{e(a)}</b></td><td width="9%">{e(b_)}</td><td width="12%" style="white-space:nowrap">{e(c)}</td><td class="s">{e(n)}</td></tr>'
            for a, b_, c, n in cond) + "</table>", 7.8)
    decided = [r for r in v["register"] if r.get("kind") == "decision"]
    ours = [] if d.get("approved") else [r for r in decided if by_default(r)]  # the approval accepts them
    for title, rows in ((t("f0.dec.agreed"), [r for r in decided if r not in ours]), (t("f0.dec.default"), ours)):
        if rows:
            D.section(title, "<table>" + "".join(
                f'<tr><td width="7%" class="s">{e(r["id"])}</td><td>{e(r.get("text"))}</td></tr>' for r in rows) + "</table>", 7.8)
    if not full:  # no room for a row each: one line per state (the page keeps the whole table)
        by: dict = {}
        for i in d["ideal"]:
            by.setdefault(t.get(f"f0.status.{i['status']}", i["status"]), []).append(t.same("f0.item.", i["item"]))
        D.section(t("f0.pdf.docs"), "".join(f"<p><b>{e(_sentence(k))}:</b> {e('; '.join(v))}.</p>" for k, v in by.items()), 7.8)
    else:
        D.section(t("f0.pdf.docs"), "<table>" + "".join(
            f'<tr><td width="27%">{e(t.same("f0.item.", i["item"]))}</td><td width="10%">{e(t.get(f"f0.status.{i['status']}", i["status"]))}</td>'
            f'<td class="s">{e(t.same("f0.note.", i["note"]))}</td></tr>' for i in d["ideal"]) + "</table>", 7.5)
    dv = v["derivation"] or {}
    if dv.get("licence") or dv.get("attribution"):
        D.section(t("f0.pdf.licence"), f'<p>{e(dv.get("attribution") or dv["licence"])}</p>', 7.8)


def render(d: dict, pdf: Path, inputs: Path, t) -> int:
    """Write the summary; returns the page count. ``d["approved"]``: the date of the approval, when there is one."""
    for scale in (1, 0.85, 0.7, 0.55, 0.4):  # a smaller façade before a page 1 that runs over
        D = Doc(f'{d["v2"]["name"]} · bim2osm · {d.get("approved") or d["date"]}')
        page1(D, d, inputs, t, scale)
        if D.doc.page_count == 1:
            break
    first = D.doc.page_count
    page2(D, d, t)
    if D.doc.page_count > first + 1:
        D.doc.delete_pages(first, D.doc.page_count - 1)
        page2(D, d, t, full=False)
    return D.save(pdf)
