"""Command line: `phantasm scan <path> [--json]`.

Exit codes: 0 = no R5, 1 = R5 fired, 2 = scan error or no tools found.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, extract, index, rules, tagging
from .model import CAPABILITIES, ServerReport


def scan(path: str | Path) -> ServerReport:
    """Scan one server repo: extract tools, tag capabilities, apply rules."""
    root = Path(path).resolve()
    report = ServerReport(server=root.name, path=str(root))
    trees, report.errors = extract.parse_repo(root)
    report.tools = extract.tools_in(trees)
    idx = index.build(root, trees)
    tagging.tag_tools(report.tools, idx)
    report.findings = rules.evaluate(report.tools, idx)
    if not report.tools:
        report.errors.append("tools not found")
    return report


def exit_code(report: ServerReport) -> int:
    if "R5" in report.rules_fired:
        return 1
    if report.errors:
        return 2
    return 0


def format_text(report: ServerReport) -> str:
    lines = [f"{report.server}  ({report.path})"]
    for err in report.errors:
        lines.append(f"  error: {err}")
    for t in report.tools:
        tags = " ".join(sorted(t.tags)) or "-"
        lines.append(f"  tool  {t.name:<16} {t.file}:{t.line:<5} tags: {tags}")
        for tag in sorted(t.tags):
            for e in t.tags[tag]:
                chain = f"  (via {' -> '.join(e.via)})" if len(e.via) > 1 else ""
                note = f"  # {e.note}" if e.note else ""
                lines.append(f"        {tag}  {e.file}:{e.line}  {e.code.strip()}{note}{chain}")
    # R2-R4 are already shown under each tool; list the rules here.
    for f in (f for f in report.findings if f.rule not in CAPABILITIES):
        lines.append(f"  {f.rule}  {f.tool or '(server)'}  {f.message}")
        if f.rule != "R5":  # R5 evidence repeats the tool evidence above
            for e in f.evidence:
                lines.append(f"        {e.file}:{e.line}  {rules.visible(e.code.strip(), 100)}")
    if "R5" in report.rules_fired:
        lines.append("  => R5 FIRES: this server combines private data, untrusted input and outbound actions")
    if not report.findings and not report.errors:
        lines.append("  no findings")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="phantasm", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version=f"phantasm {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    p_scan = sub.add_parser("scan", help="scan an MCP server repo (reads code only, never runs it)")
    p_scan.add_argument("path", help="path to a cloned server repo")
    p_scan.add_argument("--json", action="store_true", help="print the JSON report")
    args = parser.parse_args(argv)

    if not Path(args.path).is_dir():
        print(f"phantasm: not a directory: {args.path}", file=sys.stderr)
        return 2

    report = scan(args.path)
    print(json.dumps(report.to_dict(), indent=2) if args.json else format_text(report))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
