"""The terminal report: a summary, then each line of evidence once with the tools that reach it.

Everything quoted from a scanned repo goes through `clean`, because source code can hold escape
sequences that would recolor, hide or rewrite what the terminal shows.
"""

from __future__ import annotations

import os
import shutil
import sys
import textwrap

from . import rules
from .model import CAPABILITIES, Evidence, ServerReport

MAX_TOOLS = 4  # tool names listed per line of evidence
MAX_LOST = 10  # lost trails shown; the rest are in --json
STYLES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "blue": "94",
          "magenta": "35", "cyan": "36"}
RULE_COLORS = {"R1": "red", "R2": "yellow", "R3": "magenta", "R4": "blue", "R5": "red"}
TITLES = {"R1": "hidden instructions", "R2": "private data", "R3": "untrusted input", "R4": "outbound",
          "R5": "all three"}

# A model's "no" only means it saw nothing in the code it was shown.
GUESSES = {"yes": "yes", "no": "none seen", "unsure": "unsure"}


def use_color(choice: str = "auto", stream=None) -> bool:
    """auto: only in a terminal, and not when NO_COLOR is set (https://no-color.org)."""
    if choice != "auto":
        return choice == "always"
    stream = stream or sys.stdout
    return stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def clean(text: str, limit: int = 10_000) -> str:
    """One line of scanned text, with control and invisible characters made visible."""
    return rules.visible(" ".join(text.split()), limit)


class _Painter:
    def __init__(self, color: bool, width: int) -> None:
        self.color = color
        self.width = width
        self.lines: list[str] = []

    def paint(self, text: str, *styles: str) -> str:
        if not self.color or not styles:
            return text
        return f"\x1b[{';'.join(STYLES[s] for s in styles)}m{text}\x1b[0m"

    def add(self, text: str = "") -> None:
        self.lines.append(text)

    def wrapped(self, text: str, indent: int, *styles: str) -> None:
        for line in textwrap.wrap(text, max(self.width - indent, 20), break_on_hyphens=False) or [""]:
            self.add(" " * indent + self.paint(line, *styles))


def format_text(report: ServerReport, color: bool = False, width: int | None = None) -> str:
    out = _Painter(color, width or min(shutil.get_terminal_size((100, 24)).columns, 120))
    out.add(out.paint(clean(report.server), "bold") + out.paint(f"  {clean(report.path)}", "dim"))
    for err in report.errors:
        out.add(out.paint(f"error: {clean(err)}", "red"))
    if report.tools:
        _summary(report, out)
        _tools(report, out)
        _hidden_instructions(report, out)
        for tag in CAPABILITIES:
            _capability(report, tag, out)
        _lost(report, out)
        _review(report, out)
    _verdict(report, out)
    return "\n".join(out.lines).rstrip()


def _summary(report: ServerReport, out: _Painter) -> None:
    out.add()
    total = len(report.tools)
    for rule in ("R1", *CAPABILITIES):
        count = len({f.tool for f in report.findings if f.rule == rule})
        text = f"{count}/{total} tools" if count else "-"
        styles = (RULE_COLORS[rule], "bold") if count else ("dim",)
        out.add("  " + out.paint(f"{rule}  {TITLES[rule]:<21}{text}", *styles))
    fired = "R5" in report.rules_fired
    out.add("  " + out.paint(f"R5  {TITLES['R5']:<21}{'yes' if fired else 'no'}",
                             *(("red", "bold") if fired else ("dim",))))


def _heading(out: _Painter, text: str, *styles: str) -> None:
    out.add()
    out.add(out.paint(text, *(styles or ("bold",))))


def _tools(report: ServerReport, out: _Painter) -> None:
    _heading(out, f"Tools ({len(report.tools)})")
    hidden = {f.tool for f in report.findings if f.rule == "R1"}
    name_width = min(max(len(t.name) for t in report.tools), 40)
    for t in report.tools:
        marks = [out.paint(r, RULE_COLORS[r], "bold") for r in (["R1"] if t.name in hidden else []) + sorted(t.tags)]
        if t.unfollowed:
            marks.append(out.paint("?", "cyan", "bold"))
        out.add(f"  {clean(t.name):<{name_width}}  {' '.join(marks) or out.paint('-', 'dim')}")


def _evidence(out: _Painter, e: Evidence, tools: list[str], note_style: tuple[str, ...], note: str) -> None:
    out.add()
    out.add("  " + out.paint(f"{clean(e.file)}:{e.line}", "bold"))
    out.add("    " + clean(e.code, max(out.width - 4, 20)))
    out.wrapped(note, 4, *note_style)
    shown = ", ".join(clean(t) for t in tools[:MAX_TOOLS])
    more = f" +{len(tools) - MAX_TOOLS}" if len(tools) > MAX_TOOLS else ""
    out.wrapped(f"tools: {shown}{more}", 4, "dim")
    if len(e.via) > 1:
        out.wrapped(f"via: {' > '.join(map(clean, e.via))}", 4, "dim")


def _grouped(pairs) -> list[tuple[Evidence, list[str]]]:
    """(evidence, tool) pairs -> one entry per source line, most used first."""
    groups: dict[tuple, tuple[Evidence, list[str]]] = {}
    for e, tool in pairs:
        names = groups.setdefault((e.file, e.line, e.note), (e, []))[1]
        if tool not in names:
            names.append(tool)
    return sorted(groups.values(), key=lambda g: -len(g[1]))


def _hidden_instructions(report: ServerReport, out: _Painter) -> None:
    found = [f for f in report.findings if f.rule == "R1"]
    if not found:
        return
    _heading(out, "R1  hidden instructions", "red", "bold")
    for tool in dict.fromkeys(f.tool for f in found):
        mine = [f for f in found if f.tool == tool]
        where = f"  {clean(mine[0].evidence[0].file)}:{mine[0].evidence[0].line}" if mine[0].evidence else ""
        out.add()
        out.add("  " + out.paint(clean(tool or "-"), "bold") + out.paint(where, "dim"))
        for f in mine:
            out.wrapped(f"- {clean(f.message.replace(' in description', '', 1))}", 4)


def _capability(report: ServerReport, tag: str, out: _Painter) -> None:
    groups = _grouped((e, t.name) for t in report.tools for e in t.tags.get(tag, []))
    if not groups:
        return
    _heading(out, f"{tag}  {TITLES[tag]}", RULE_COLORS[tag], "bold")
    for e, tools in groups:
        _evidence(out, e, tools, (RULE_COLORS[tag],), clean(e.note))


def _lost(report: ServerReport, out: _Painter) -> None:
    groups = _grouped((e, t.name) for t in report.tools for e in t.unfollowed)
    if not groups:
        return
    _heading(out, "?  not followed", "cyan", "bold")
    for e, tools in groups[:MAX_LOST]:
        _evidence(out, e, tools, ("cyan",), clean(e.note))
    if len(groups) > MAX_LOST:
        out.add()
        out.add("  " + out.paint(f"+{len(groups) - MAX_LOST} more (--json)", "dim"))


def _review(report: ServerReport, out: _Painter) -> None:
    if not report.review:
        return
    _heading(out, f"AI guesses  {clean(report.review.model)}", "green", "bold")
    out.wrapped("About the lines marked ?. Not findings: check them by hand.", 2, "dim")
    if not report.review.opinions:
        out.add()
        out.add("  nothing to ask about")
    for o in report.review.opinions:
        out.add()
        out.add("  " + out.paint(f"{clean(o.evidence.file)}:{o.evidence.line}", "bold"))
        if o.error:
            out.wrapped(clean(o.error), 4, "dim")
            continue
        out.wrapped(", ".join(f"{TITLES[tag]}: {GUESSES[answer]}" for tag, answer in o.answers.items()), 4, "green")
        out.wrapped(clean(o.reason), 4)
    if report.review.skipped:
        out.add()
        out.add("  " + out.paint(f"+{report.review.skipped} lines not asked about", "dim"))


def _verdict(report: ServerReport, out: _Painter) -> None:
    out.add()
    if "R5" in report.rules_fired:
        r5 = next(f for f in report.findings if f.rule == "R5")
        out.wrapped("R5 fires: private data + untrusted input + outbound.", 0,
                    "red", "bold")
        for part in r5.message.split("; "):  # the lists of tools are shown above
            if part.startswith("only likely"):
                out.wrapped(part[0].upper() + part[1:] + ".", 0, "yellow")
    elif report.tools and not report.findings:
        out.wrapped("No findings (not proof of safety).", 0, "bold")
    lost = sum(bool(t.unfollowed) for t in report.tools)
    if lost:
        out.wrapped(f"Incomplete: {lost}/{len(report.tools)} tools not fully followed (?).", 0, "cyan")
