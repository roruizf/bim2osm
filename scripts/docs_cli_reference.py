"""Write docs/reference/cli.md from the CLI's own parser, so the reference never drifts from the code.

Run: uv run python scripts/docs_cli_reference.py   (CI fails when the page is out of date)
"""

from __future__ import annotations

import argparse
from pathlib import Path

from bim2osm.cli import build_parser

OUT = Path(__file__).resolve().parents[1] / "docs" / "reference" / "cli.md"

GROUPS = [
    ("Projects and approvals", ["workspace", "ingest", "status", "run", "approve", "migrate"]),
    ("Phase steps", ["dossier", "ifcplan", "normalize", "programme", "schema", "rooms", "board", "openings",
                         "audit", "lists", "sheets", "report", "deliver", "model-report", "viewer",
                         "envelope-check", "handedits"]),
    ("Outside the workflow", ["export", "freefloat", "baseline", "verify"]),
    ("Earlier route (plan drafts by tree splitting)", ["extract", "review", "apply", "cuts", "split", "cut", "done",
                                                       "level", "propose", "stack", "build"]),
]


def _usage(p: argparse.ArgumentParser) -> str:
    return " ".join(p.format_usage().split())[len("usage: "):]


def render() -> str:
    parser = build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    helps = {a.dest: a.help or "" for a in sub._choices_actions}
    seen: set[str] = set()
    L = ["# CLI reference", "",
         ("Every command of `bim2osm`, generated from the tool itself (`scripts/docs_cli_reference.py`). "
          "`<project>` is a bare name in the workspace or a path. Run `bim2osm <command> --help` for the same text."),
         ""]
    for title, names in GROUPS + [("Other", sorted(set(sub.choices) - {n for _, ns in GROUPS for n in ns}))]:
        names = [n for n in names if n in sub.choices]
        if not names:
            continue
        L += [f"## {title}", "", "| Command | What it does |", "|---|---|"]
        L += [f"| [`{n}`](#{n}) | {helps.get(n, '').replace('|', '/')} |" for n in names]
        L.append("")
        for n in names:
            seen.add(n)
            p = sub.choices[n]
            L += [f"### {n}", "", helps.get(n, ""), "", "```text", _usage(p), "```", ""]
            rows = []
            for a in p._actions:
                if isinstance(a, argparse._HelpAction):
                    continue
                if a.help == argparse.SUPPRESS:
                    continue
                name = ", ".join(a.option_strings) or (a.metavar if isinstance(a.metavar, str) else a.dest)
                h = (a.help or "").replace("|", "/").replace("\n", " ")
                if a.choices and not a.option_strings:
                    h = (h + " " if h else "") + "one of: " + ", ".join(f"`{c}`" for c in a.choices)
                rows.append(f"| `{name}` | {h} |")
            if rows:
                L += ["| Argument | Meaning |", "|---|---|", *rows, ""]
    return "\n".join(L).rstrip() + "\n"


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(), encoding="utf-8")
    print(OUT)
