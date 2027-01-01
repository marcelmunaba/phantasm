"""Command line: `phantasm scan <path> [--json] [--color auto|always|never]`.

Exit codes: 0 = no R5, 1 = R5 fired, 2 = scan error or no tools found.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, extract, gitinfo, index, rules, tagging
from .model import ServerReport
from .report import format_text, use_color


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="phantasm", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version=f"phantasm {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    p_scan = sub.add_parser("scan", help="scan an MCP server repo (reads code only, never runs it)")
    p_scan.add_argument("path", help="path to a cloned server repo, or a single .py file")
    p_scan.add_argument("--json", action="store_true", help="print the JSON report")
    p_scan.add_argument("--color", choices=("auto", "always", "never"), default="auto",
                        help="color the text report (auto: only in a terminal)")
    args = parser.parse_args(argv)

    target = Path(args.path)
    if not (target.is_dir() or (target.is_file() and target.suffix == ".py")):
        print(f"phantasm: not a folder or .py file: {args.path}", file=sys.stderr)
        return 2

    report = scan(args.path)
    print(json.dumps(report.to_dict(), indent=2) if args.json else format_text(report, use_color(args.color)))
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
