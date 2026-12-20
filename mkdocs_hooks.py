"""MkDocs hooks for the bim2osm site.

The docs/*.md files are the source of truth and read well on GitHub. These hooks adapt them to the site without
editing them:

1. Relative links to files outside docs/ (../skills/..., ../src/..., ../LICENSE) become absolute links to the repo.
2. GitHub callouts (> [!WARNING], > [!NOTE], ...) become Material admonitions.
"""

from __future__ import annotations

import os
import re

REPO_URL = "https://github.com/roruizf/bim2osm"
BRANCH = "main"

# [text](target) or [text](target "title"); links with a scheme and bare anchors are left alone.
_LINK_RE = re.compile(r"(?P<pre>\]\()(?P<target>[^)\s]+)(?P<post>(?:\s+\"[^\"]*\")?\))")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")

_CALLOUT_RE = re.compile(r"^(?P<indent>\s*)>\s*\[!(?P<kind>NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", re.I)
_CALLOUT_KIND = {
    "note": "note",
    "tip": "tip",
    "important": "info",
    "warning": "warning",
    "caution": "danger",
}
_CALLOUT_TITLE = {
    "note": "Note",
    "tip": "Tip",
    "important": "Important",
    "warning": "Warning",
    "caution": "Caution",
}


def _split_fences(markdown: str):
    """Yield (in_code, line) so code blocks are never touched."""
    in_fence = False
    for line in markdown.split("\n"):
        if _FENCE_RE.match(line):
            yield True, line
            in_fence = not in_fence
            continue
        yield in_fence, line


def _rewrite_links(line: str, page_dir: str, docs_dir: str, repo_root: str) -> str:
    def repl(m: re.Match) -> str:
        target = m.group("target")
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith(("#", "/")):
            return m.group(0)
        path, sep, frag = target.partition("#")
        if not path:
            return m.group(0)
        abs_path = os.path.normpath(os.path.join(page_dir, path))
        if abs_path == docs_dir or abs_path.startswith(docs_dir + os.sep):
            return m.group(0)
        rel = os.path.relpath(abs_path, repo_root)
        if rel.startswith(".."):
            return m.group(0)  # outside the repo: left as is
        kind = "tree" if os.path.isdir(abs_path) else "blob"
        url = f"{REPO_URL}/{kind}/{BRANCH}/{rel.replace(os.sep, '/')}"
        if sep:
            url += "#" + frag
        return f"{m.group('pre')}{url}{m.group('post')}"

    return _LINK_RE.sub(repl, line)


def _convert_callouts(lines: list[tuple[bool, str]]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(lines):
        in_code, line = lines[i]
        m = None if in_code else _CALLOUT_RE.match(line)
        if not m:
            out.append(line)
            i += 1
            continue
        indent = m.group("indent")
        key = m.group("kind").lower()
        out.append(f'{indent}!!! {_CALLOUT_KIND[key]} "{_CALLOUT_TITLE[key]}"')
        i += 1
        quote_re = re.compile(r"^" + re.escape(indent) + r">\s?(.*)$")
        while i < len(lines) and not lines[i][0]:
            q = quote_re.match(lines[i][1])
            if not q:
                break
            body = q.group(1)
            out.append(f"{indent}    {body}" if body.strip() else "")
            i += 1
        out.append("")
    return out


def on_page_markdown(markdown, page, config, files):
    docs_dir = os.path.normpath(config["docs_dir"])
    repo_root = os.path.dirname(os.path.normpath(config["config_file_path"]))
    page_dir = os.path.dirname(os.path.join(docs_dir, page.file.src_path))

    lines = []
    for in_code, line in _split_fences(markdown):
        if not in_code:
            line = _rewrite_links(line, page_dir, docs_dir, repo_root)
        lines.append((in_code, line))
    return "\n".join(_convert_callouts(lines))
