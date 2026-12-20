"""One self-contained HTML page from the guide pages (a private preview of the site).

Usage: .venv-docs/bin/python scripts/docs_single_page.py out.html
"""
import base64
import re
import sys
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import mkdocs_hooks as H

DOCS = ROOT / "docs"
PAGES = [("home", "index.md", "Overview"), ("install", "getting-started/installation.md", "Install"),
         ("quickstart", "getting-started/quickstart.md", "Quickstart"), ("how", "guide/how-it-works.md", "How it works"),
         ("example", "guide/walkthrough.md", "Worked example"), ("folder", "guide/project-folder.md", "Project folder"),
         ("agent", "guide/agent-skill.md", "With an agent"), ("roadmap", "reference/roadmap.md", "Roadmap")]
ids = {p: i for i, p, _ in PAGES}
def data_uri(path):
    mime = "image/svg+xml" if path.suffix == ".svg" else "image/png"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()
sections, nav = [], []
for sid, rel, label in PAGES:
    src = (DOCS / rel).read_text(encoding="utf-8")
    page_dir = (DOCS / rel).parent
    lines = list(H._split_fences(src))
    src = "\n".join(H._convert_callouts(lines))
    md = markdown.Markdown(extensions=["admonition", "attr_list", "md_in_html", "tables", "fenced_code", "toc"],
                           extension_configs={"toc": {"slugify": lambda v, s, sid=sid: sid + "-" + re.sub(r"[^a-z0-9]+", "-", v.lower()).strip("-")}})
    html = md.convert(src)
    def img(m, page_dir=page_dir):
        p = (page_dir / m.group(2)).resolve()
        return f'{m.group(1)}"{data_uri(p)}"'
    html = re.sub(r'(<img[^>]*?src=)"([^"]+)"', img, html)
    def link(m, page_dir=page_dir):
        href = m.group(1)
        if href.startswith(("http", "#", "mailto")):
            return m.group(0)
        target = (page_dir / href.split("#")[0]).resolve()
        r = target.relative_to(DOCS).as_posix() if DOCS in target.parents else None
        if r in ids:
            return f'href="#{ids[r]}"'
        repo = target.relative_to(ROOT).as_posix() if ROOT in target.parents or target == ROOT else href
        return f'href="https://github.com/roruizf/bim2osm/blob/main/{repo}"'
    html = re.sub(r'href="([^"]+)"', link, html)
    sections.append(f'<section id="{sid}">{html}</section>')
    nav.append(f'<a href="#{sid}">{label}</a>')

page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>bim2osm documentation</title>
<meta name="claude:search" content="Documentation for bim2osm, a command line tool and agent skill that turns a building's IFC model into an EnergyPlus-clean OpenStudio geometry model through six phases, each approved by the modeller. A reading page with diagrams of the method, installation, a quickstart, a worked example of an open housing block, the project folder layout and a roadmap. Similar to a software manual or developer docs site.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
:root{{color-scheme:light dark;--bg:light-dark(#FAFAFA,#18181A);--ink:light-dark(#2A2A2D,#E6E6E3);--ink2:light-dark(#55555A,#B4B4B0);--rule:light-dark(#E7E7E3,#34343A);--tint:light-dark(#F1F1EE,#232327);--acc:light-dark(#9A6A1E,#D9A85A);--accs:light-dark(#F7F1E6,#2C2619)}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.7 "Inter",system-ui,sans-serif;overflow-x:clip}}
header{{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--rule)}}
header .in{{max-width:1080px;margin:0 auto;padding:10px 20px;display:flex;gap:18px;align-items:center}}
header b{{font-size:17px;font-weight:700;letter-spacing:-.01em;flex:none}}
nav{{display:flex;gap:4px;overflow-x:auto;scrollbar-width:none}}nav a{{flex:none;color:var(--ink2);text-decoration:none;padding:8px 10px;border-radius:6px;font-size:14.5px}}
nav a:hover,nav a.on{{background:var(--tint);color:var(--ink)}}
main{{max-width:760px;margin:0 auto;padding:24px 20px 80px}}
section{{padding-top:8px;border-bottom:1px solid var(--rule);padding-bottom:40px;margin-bottom:24px}}
h1{{font-size:clamp(32px,5vw,44px);line-height:1.08;letter-spacing:-.02em;margin:32px 0 18px;font-weight:700;text-wrap:balance}}
h2{{font-size:24px;line-height:1.2;margin:40px 0 12px;font-weight:650;letter-spacing:-.01em}}h3{{font-size:18px;margin:28px 0 8px}}
a{{color:var(--ink);text-decoration-color:var(--acc);text-underline-offset:3px;overflow-wrap:anywhere}}html{{scroll-padding-top:72px}}
p,li{{max-width:68ch}}code{{font:14px "IBM Plex Mono",ui-monospace,monospace;background:var(--tint);padding:1px 5px;border-radius:4px;overflow-wrap:anywhere}}
pre{{background:var(--tint);border:1px solid var(--rule);border-radius:6px;padding:14px 16px;overflow-x:auto}}pre code{{background:none;padding:0;overflow-wrap:normal}}
table{{border-collapse:collapse;width:100%;font-size:15px;display:block;overflow-x:auto}}th,td{{text-align:left;padding:9px 12px;border-bottom:1px solid var(--rule);vertical-align:top}}th{{font-weight:600}}
img{{max-width:100%;height:auto;border:1px solid var(--rule);border-radius:6px;background:#fff}}
p:has(>img[src^="data:image/svg"]){{overflow-x:auto}}img[src^="data:image/svg"]{{min-width:600px;border:0;background:transparent}}
.admonition{{background:var(--tint);border:1px solid var(--rule);border-radius:6px;padding:4px 18px;margin:20px 0}}.admonition-title{{font-weight:600;color:var(--acc)}}
.headerlink{{display:none}}
blockquote{{margin:16px 0;padding:2px 16px;border-left:2px solid var(--rule);color:var(--ink2)}}
.foot{{color:var(--ink2);font-size:14px}}
@media(max-width:600px){{body{{font-size:16px}}header .in{{padding:8px 12px}}main{{padding:12px 16px 60px}}}}
</style></head><body>
<header><div class="in"><b>bim2osm</b><nav>{''.join(nav)}</nav></div></header>
<main>{''.join(sections)}
<p class="foot">Preview of the documentation site (version 0.5.0). The modeller manual, the command guide and the CLI reference are in the repository under <code>docs/</code>.</p></main>
<script>{{const a=[...document.querySelectorAll('nav a')],s=a.map(x=>document.querySelector(x.getAttribute('href')));const io=new IntersectionObserver(e=>{{for(const x of e)if(x.isIntersecting)a.forEach((l,i)=>l.classList.toggle('on',s[i]===x.target))}},{{rootMargin:'-40% 0px -55% 0px'}});s.forEach(x=>io.observe(x))}}</script>
</body></html>"""
out = Path(sys.argv[1]); out.write_text(page, encoding="utf-8"); print(out, len(page)//1024, "KB")
