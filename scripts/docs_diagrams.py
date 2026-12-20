"""Draw the documentation diagrams (docs/assets/diagrams/*.svg).

One script, so the diagrams are reproducible and share one look: the R2F palette of docs/stylesheets/extra.css,
Inter for names, IBM Plex Mono for technical sublabels, white paper, hairline borders, orthogonal
connectors, one accent per diagram. Geometry sits on a 4 px grid. Run: python scripts/docs_diagrams.py
"""

from __future__ import annotations

from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "docs" / "assets" / "diagrams"

INK, INK2, INK3 = "#2A2A2D", "#55555A", "#77777B"
PAPER, TINT, RULE, SOFT = "#FAFAFA", "#F4F4F2", "#E7E7E3", "#EFEFEC"
ACCENT, ACCENT_SOFT = "#9A6A1E", "#F7F1E6"
SANS = "Inter, Helvetica, Arial, sans-serif"
MONO = "IBM Plex Mono, SFMono-Regular, Menlo, monospace"


class Svg:
    def __init__(self, slug: str, w: int, h: int, title: str, desc: str):
        self.slug, self.w, self.h = slug, w, h
        self.arrows: list[str] = []
        self.labels: list[str] = []
        self.nodes: list[str] = []
        self.head = (f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img" '
                     f'aria-labelledby="{slug}-title {slug}-desc">\n'
                     f'<title id="{slug}-title">{escape(title)}</title>\n<desc id="{slug}-desc">{escape(desc)}</desc>\n'
                     '<defs>\n'
                     f'<marker id="{slug}-arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
                     f'<polygon points="0 0, 8 3, 0 6" fill="{INK2}"/></marker>\n'
                     f'<marker id="{slug}-arrow-accent" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
                     f'<polygon points="0 0, 8 3, 0 6" fill="{ACCENT}"/></marker>\n'
                     '</defs>\n'
                     f'<rect width="100%" height="100%" fill="#ffffff"/>\n')

    # ---- connectors (drawn first, behind the nodes)
    def line(self, x1, y1, x2, y2, accent=False, dashed=False, head=True):
        c = ACCENT if accent else INK2
        m = f' marker-end="url(#{self.slug}-arrow{"-accent" if accent else ""})"' if head else ""
        d = ' stroke-dasharray="5,4"' if dashed else ""
        self.arrows.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" stroke-width="1.2"{d}{m}/>')

    def path(self, d, accent=False, dashed=False, head=True):
        c = ACCENT if accent else INK2
        m = f' marker-end="url(#{self.slug}-arrow{"-accent" if accent else ""})"' if head else ""
        da = ' stroke-dasharray="5,4"' if dashed else ""
        self.arrows.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="1.2"{da}{m}/>')

    def label(self, x, y, text, anchor="middle"):
        """An arrow label on an opaque paper mask; (x, y) is the text baseline anchor."""
        w = 7 * len(text) + 12
        rx = x - w / 2 if anchor == "middle" else x - 6 if anchor == "start" else x - w + 6
        self.labels.append(f'<rect x="{rx:.0f}" y="{y - 12}" width="{w}" height="16" fill="#ffffff"/>'
                           f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="{MONO}" font-size="10" '
                           f'font-weight="500" letter-spacing="0.08em" fill="{INK2}">{escape(text)}</text>')

    # ---- nodes
    def box(self, x, y, w, h, name, sub="", tag="", kind="step"):
        """kind: step | accent | optional | soft | terminal."""
        fill, stroke, sw, dash, rx = PAPER, INK, 1.2, "", 4
        if kind == "accent":
            fill, stroke, sw = ACCENT_SOFT, ACCENT, 1.4
        elif kind == "optional":
            stroke, dash = INK2, ' stroke-dasharray="5,4"'
        elif kind == "soft":
            fill, stroke = SOFT, INK2
        elif kind == "terminal":
            fill, stroke, rx = SOFT, INK2, h // 2
        out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="#ffffff"/>',
               (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" '
                f'stroke-width="{sw}"{dash}/>')]
        cx = x + w / 2
        if tag:
            tw = 7 * len(tag) + 10
            out.append(f'<rect x="{x + 8}" y="{y + 8}" width="{tw}" height="16" rx="2" fill="#ffffff" stroke="{RULE}"/>'
                       f'<text x="{x + 8 + tw / 2}" y="{y + 20}" text-anchor="middle" font-family="{MONO}" font-size="10" '
                       f'font-weight="600" letter-spacing="0.06em" fill="{ACCENT if kind == "accent" else INK2}">{escape(tag)}</text>')
        ny = y + h / 2 + (5 if not sub else -2)
        if tag:
            ny += 6
        out.append(f'<text x="{cx}" y="{ny:.0f}" text-anchor="middle" font-family="{SANS}" font-size="14" '
                   f'font-weight="600" fill="{INK}">{escape(name)}</text>')
        if sub:
            out.append(f'<text x="{cx}" y="{ny + 18:.0f}" text-anchor="middle" font-family="{MONO}" font-size="10" '
                       f'fill="{INK2}">{escape(sub)}</text>')
        self.nodes.append("\n".join(out))

    def text(self, x, y, s, size=10, mono=True, color=INK3, anchor="start", weight=500, spacing="0.08em"):
        self.nodes.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-family="{MONO if mono else SANS}" '
                          f'font-size="{size}" font-weight="{weight}" letter-spacing="{spacing}" fill="{color}">'
                          f'{escape(s)}</text>')

    def raw(self, s):
        self.nodes.append(s)

    def legend(self, y, items):
        out = [f'<line x1="24" y1="{y}" x2="{self.w - 24}" y2="{y}" stroke="{RULE}"/>']
        x = 24
        for kind, text in items:
            if kind == "step":
                out.append(f'<rect x="{x}" y="{y + 16}" width="28" height="16" rx="3" fill="{PAPER}" stroke="{INK}"/>')
            elif kind == "optional":
                out.append(f'<rect x="{x}" y="{y + 16}" width="28" height="16" rx="3" fill="{PAPER}" stroke="{INK2}" '
                           'stroke-dasharray="5,4"/>')
            elif kind == "accent":
                out.append(f'<rect x="{x}" y="{y + 16}" width="28" height="16" rx="3" fill="{ACCENT_SOFT}" '
                           f'stroke="{ACCENT}"/>')
            elif kind == "gate":
                out.append(f'<polygon points="{x + 14},{y + 16} {x + 22},{y + 24} {x + 14},{y + 32} {x + 6},{y + 24}" '
                           f'fill="#ffffff" stroke="{INK}"/>')
            elif kind == "dashed":
                out.append(f'<line x1="{x}" y1="{y + 24}" x2="{x + 28}" y2="{y + 24}" stroke="{INK2}" '
                           'stroke-dasharray="5,4"/>')
            out.append(f'<text x="{x + 36}" y="{y + 28}" font-family="{MONO}" font-size="10" letter-spacing="0.06em" '
                       f'fill="{INK2}">{escape(text)}</text>')
            x += 36 + 7 * len(text) + 24
        self.nodes.append("\n".join(out))

    def write(self) -> Path:
        OUT.mkdir(parents=True, exist_ok=True)
        body = (self.head + "<!-- connectors -->\n" + "\n".join(self.arrows) + "\n<!-- nodes -->\n"
                + "\n".join(self.nodes) + "\n<!-- labels -->\n" + "\n".join(self.labels) + "\n</svg>\n")
        f = OUT / f"{self.slug}.svg"
        f.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + body, encoding="utf-8")
        return f


def gate(s: Svg, x, y):
    s.raw(f'<polygon points="{x},{y - 8} {x + 8},{y} {x},{y + 8} {x - 8},{y}" fill="#ffffff" stroke="{INK}" '
          'stroke-width="1.2"/>')


def phases() -> Path:
    """The workflow: six phases in three groups, the modeller's approval after each."""
    rows = [("1", "Open the project", "card · building dossier", "review page", "step"),
            ("2", "Read the building", "normalised plans · room programme", "review page", "step"),
            ("3", "Fix outlines and verticals", "outline per storey · stacks", "editor, tab 1", "step"),
            ("4", "Draw the rooms", "one polygon per room", "editor, tab 2", "step"),
            ("5", "Define openings, shading and zones", "windows · shades · zones", "review page · 3D", "step"),
            ("6", "Compile, audit and deliver", "OSM · audit G1–G11 · package", "review page · 3D", "accent")]
    groups = [("Prepare", "PHASES 1–2", 0, 1), ("Build the geometry", "PHASES 3–5", 2, 4), ("Deliver", "PHASE 6", 5, 5)]
    top, h, gap = 64, 56, 32
    W = 780
    ys = [top + i * (h + gap) for i in range(len(rows))]
    H = ys[-1] + h + 120
    s = Svg("phases", W, H, "The bim2osm workflow",
            "Six phases in three groups (Prepare, Build the geometry, Deliver), from opening the project to the "
            "delivered OpenStudio model; the modeller approves each phase before the next starts.")
    s.text(24, 36, "GROUP", color=INK3)
    s.text(196, 36, "PHASE · WHAT IT PRODUCES", color=INK3)
    s.text(576, 36, "APPROVAL · YOU DECIDE IN", color=INK3)
    bx, bw = 196, 350
    for i in range(len(rows) - 1):
        s.line(bx + bw // 2, ys[i] + h, bx + bw // 2, ys[i + 1] - 2, accent=(i == 4))
    for i, (code, name, sub, where, kind) in enumerate(rows):
        s.box(bx, ys[i], bw, h, name, sub, tag=code, kind=kind)
        gy = ys[i] + h // 2
        s.line(bx + bw, gy, 576, gy, head=False)
        gate(s, 584, gy)
        s.text(600, gy + 4, where, color=INK2, spacing="0.02em")
    for name, sub, a, b in groups:
        y1, y2 = ys[a], ys[b] + h
        s.raw(f'<line x1="172" y1="{y1}" x2="172" y2="{y2}" stroke="{INK3}" stroke-width="1"/>'
              f'<line x1="168" y1="{y1}" x2="172" y2="{y1}" stroke="{INK3}"/>'
              f'<line x1="168" y1="{y2}" x2="172" y2="{y2}" stroke="{INK3}"/>')
        mid = (y1 + y2) // 2
        s.text(156, mid - 2, name, size=13, mono=False, color=INK, anchor="end", weight=650, spacing="0")
        s.text(156, mid + 14, sub, size=9, color=INK3, anchor="end")
    s.legend(H - 56, [("step", "PHASE"), ("accent", "THE DELIVERABLE"), ("gate", "APPROVAL BY THE MODELLER")])
    return s.write()


def architecture() -> Path:
    """Sources -> A -> B -> C -> OSM -> audit, with the human correcting in B."""
    W, H = 640, 712
    s = Svg("architecture", W, H, "From documents to a checked model",
            "Any source is normalised into a plan per storey (A), redrawn as a zero-thickness energy schema (B) where "
            "every human correction happens, compiled deterministically into an OpenStudio model (C) and audited.")
    cx, bw, bh = 240, 288, 56
    bx = cx - bw // 2
    ys = [40, 136, 232, 344, 440, 536]
    nodes = [("Project documents", "IFC · weather (PDF, DWG: roadmap)", "", "soft"),
             ("Normalised plan", "metres · common frame · north", "PHASE 2", "step"),
             ("Energy schema", "zero-thickness walls · DXF/storey", "PHASES 3–5", "accent"),
             ("Compiler", "deterministic · Dragonfly → OSM", "PHASES 5–6", "step"),
             ("OpenStudio model", ".osm · generic constructions", "", "step"),
             ("Audit G1–G11", "EnergyPlus · closure · adjacency", "", "step")]
    for i in range(len(ys) - 1):
        a = (i == 1 or i == 2)
        s.line(cx, ys[i] + bh, cx, ys[i + 1] - 2, accent=False)
        del a
    s.label(cx + 8, ys[0] + bh + 24, "INGEST", anchor="start")
    s.label(cx + 8, ys[1] + bh + 24, "SCHEMA", anchor="start")
    s.label(cx + 8, ys[2] + bh + 36, "COMPILE", anchor="start")
    # the modeller corrects B in the editors
    ex, ew = 448, 168
    s.line(ex, ys[2] + bh // 2, bx + bw + 2, ys[2] + bh // 2, accent=True)
    s.label(ex - 40, ys[2] + bh // 2 - 8, "EDITS", anchor="middle")
    # audit fails -> back to B (dashed, left side)
    s.path(f"M{bx},{ys[5] + bh // 2} H{bx - 44} Q{bx - 52},{ys[5] + bh // 2} {bx - 52},{ys[5] + bh // 2 - 8} "
           f"V{ys[2] + bh // 2 + 8} Q{bx - 52},{ys[2] + bh // 2} {bx - 44},{ys[2] + bh // 2} H{bx - 2}", dashed=True)
    s.label(bx - 44, (ys[2] + ys[5]) // 2 + bh // 2 + 4, "FAIL", anchor="start")
    # deliverables
    s.line(cx, ys[5] + bh, cx, 640 - 2)
    s.label(cx + 8, ys[5] + bh + 28, "PASS", anchor="start")
    for i, (n, sub, tag, kind) in enumerate(nodes):
        s.box(bx, ys[i], bw, bh, n, sub, tag=tag, kind=kind)
    s.box(ex, ys[2], ew, bh, "Modeller", "editor · phases 3–4", kind="terminal")
    s.box(bx - 40, 640, bw + 80, 56, "Delivered package", "OSM · sheets · Excel · report · 3D viewer", kind="terminal")
    s.text(ex, ys[2] - 16, "FIX GEOMETRY HERE,", color=ACCENT)
    s.text(ex, ys[2] - 4, "NEVER IN THE OSM", color=ACCENT)
    return s.write()


def gate_loop() -> Path:
    """One approval: who does what, in order."""
    W = 640
    lanes = [("AGENT", 24), ("BIM2OSM CLI", 232), ("MODELLER", 440)]
    lw = 176
    steps = [(0, "Run the phase", "bim2osm run <p> --from 4", "step"),
             (1, "Write the package", "revisions/rev-NN/", "step"),
             (2, "Review and answer", "review page or editor", "step"),
             (0, "Echo the feedback", "feedback.yaml, echoed", "step"),
             (2, "Say ok", "or correct and loop", "step"),
             (1, "Approve the phase", "bim2osm approve <p> 4", "accent")]
    top, h, gap = 88, 56, 28
    ys = [top + i * (h + gap) for i in range(len(steps))]
    H = ys[-1] + h + 96
    s = Svg("gate-loop", W, H, "One approval, step by step",
            "The agent runs a phase, the CLI writes a numbered revision with a review page, the modeller answers, "
            "the agent echoes the feedback and, on ok, the CLI approves the phase and pins the files by hash.")
    for k, (name, x) in enumerate(lanes):
        if k:
            s.raw(f'<line x1="{x - 16}" y1="24" x2="{x - 16}" y2="{H - 72}" stroke="{RULE}"/>')
        s.text(x + lw // 2, 36, name, anchor="middle", color=INK2, weight=600)
    cxs = [x + lw // 2 for _, x in lanes]
    for i in range(len(steps) - 1):
        la, lb = steps[i][0], steps[i + 1][0]
        y1, y2 = ys[i] + h, ys[i + 1]
        if la == lb:
            s.line(cxs[la], y1, cxs[lb], y2 - 2)
        else:
            mid = y1 + gap // 2
            sx, ex = cxs[la], cxs[lb]
            r = 8 if ex > sx else -8
            s.path(f"M{sx},{y1} V{mid - 8} Q{sx},{mid} {sx + r},{mid} H{ex - r} Q{ex},{mid} {ex},{mid + 8} V{y2 - 2}",
                   accent=(i == 4))
    # correction loop: modeller "correct" back to agent run (dashed, right edge)
    yb = ys[4] + h // 2
    xr = lanes[2][1] + lw + 12
    s.path(f"M{lanes[2][1] + lw},{yb} H{xr - 8} Q{xr},{yb} {xr},{yb - 8} V{ys[0] - 12} Q{xr},{ys[0] - 20} "
           f"{xr - 8},{ys[0] - 20} H{cxs[0] + 8} Q{cxs[0]},{ys[0] - 20} {cxs[0]},{ys[0] - 12} V{ys[0] - 2}",
           dashed=True)
    s.label((cxs[1] + cxs[2]) // 2, ys[0] - 16, "CORRECTIONS")
    for i, (lane, name, sub, kind) in enumerate(steps):
        s.box(lanes[lane][1], ys[i], lw, h, name, sub, kind=kind)
    s.text(24, H - 40, "Approved files are copied to the phase folder and pinned by hash in 98-log/state.yaml;",
           color=INK2, spacing="0.01em")
    s.text(24, H - 24, "changing an earlier phase marks the later ones stale until they are approved again.",
           color=INK2, spacing="0.01em")
    return s.write()


if __name__ == "__main__":
    for f in (phases(), architecture(), gate_loop()):
        print(f)
