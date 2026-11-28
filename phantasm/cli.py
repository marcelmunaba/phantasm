"""Command line: `phantasm scan <path> [--json]`.

Exit codes: 0 = no R5, 1 = R5 fired, 2 = scan error or no tools found.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, extract, gitinfo, index, rules, tagging
from .model import ServerReport


def scan(path: str | Path) -> ServerReport:
    """Scan one server repo (a folder) or a single .py file: extract tools, tag, apply rules."""
    target = Path(path).resolve()
    only = [target] if target.is_file() else None
    root = target.parent if only else target
    report = ServerReport(server=target.stem if only else root.name, path=str(target),
                          commit=gitinfo.head_commit(root), scanner_version=__version__)
    trees, report.errors = extract.parse_repo(root, only)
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
    # R2-R4 are already shown under each tool. R1: one block per tool, description line once.
    r1_by_tool: dict[str, list] = {}
    for f in report.findings:
        if f.rule == "R1":
            r1_by_tool.setdefault(f.tool, []).append(f)
    for tool, found in r1_by_tool.items():
        lines.append(f"  R1  {tool}  hidden instructions in description ({len(found)} signs)")
        for e in found[0].evidence:
            lines.append(f"        {e.file}:{e.line}  {rules.visible(e.code.strip(), 100)}")
        for f in found:
            lines.append(f"        - {f.message.replace(' in description', '')}")
    for f in report.findings:
        if f.rule == "R5":  # its evidence repeats the tool evidence above
            lines.append(f"  R5  (server)  {f.message}")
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
    p_scan.add_argument("path", help="path to a cloned server repo, or a single .py file")
    p_scan.add_argument("--json", action="store_true", help="print the JSON report")
    args = parser.parse_args(argv)

    target = Path(args.path)
    if not (target.is_dir() or (target.is_file() and target.suffix == ".py")):
        print(f"phantasm: not a folder or .py file: {args.path}", file=sys.stderr)
        return 2

    report = scan(args.path)
    print(json.dumps(report.to_dict(), indent=2) if args.json else format_text(report))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
