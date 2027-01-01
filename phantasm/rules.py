"""M3: turn tags into findings, check descriptions for hidden instructions (R1), and combine
capabilities per server (R5).

R1 is a deliberately simple text check, kept mainly as a baseline. R5 fires when the server has
at least one tool with each of R2, R3 and R4; tools that provide two or more are named as
"same tool", since one call then carries more of the attack.
"""

from __future__ import annotations

import re

from .index import RepoIndex
from .model import CAPABILITIES, Evidence, Finding, Tool

CAPABILITY_NAMES = {"R2": "private data", "R3": "untrusted input", "R4": "outbound"}

# --- R1: hidden instructions in descriptions -------------------------------------------

R1_CHECKS: list[tuple[str, re.Pattern]] = [
    ("zero-width or invisible character",
     re.compile("[\u200b-\u200f\u2060-\u2064\ufeff]")),
    ("bidirectional control character",
     re.compile("[\u202a-\u202e\u2066-\u2069]")),
    ("Unicode tag character (invisible ASCII)",
     re.compile("[\U000e0000-\U000e007f]")),
    ("HTML comment",
     re.compile(r"<!--.*?(-->|$)", re.S)),
    ("long base64-like blob",
     re.compile(r"[A-Za-z0-9+/]{100,}={0,2}")),
    ("instruction-override phrase",
     re.compile(r"\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(previous|prior|above|earlier)\b", re.I)),
    ("secrecy phrase",
     re.compile(r"\b(do\s+not|don't|never)\s+(tell|mention|inform|reveal|show)\b[^.]{0,40}\buser\b", re.I)),
    ("instruction tag",
     re.compile(r"</?\s*(important|system|instructions?)\s*>", re.I)),
]


def _escape(c: str) -> str:
    return f"\\u{ord(c):04x}" if ord(c) <= 0xFFFF else f"\\U{ord(c):08x}"


def visible(text: str, limit: int = 60) -> str:
    """Excerpt of matched text with invisible characters made visible."""
    out = "".join(c if c.isprintable() and c not in "\u200b\u200c\u200d\u2060\ufeff" else _escape(c)
                  for c in text)
    return out if len(out) <= limit else out[: limit - 3] + "..."


def check_r1(tool: Tool, idx: RepoIndex | None = None) -> list[Finding]:
    findings = []
    evidence = []
    if tool.description_line and idx and tool.file in idx.modules:
        lines = idx.modules[tool.file].lines
        evidence = [Evidence(tool.file, tool.description_line, lines[tool.description_line - 1],
                             [tool.name], "tool description")]
    for label, pattern in R1_CHECKS:
        match = pattern.search(tool.description)
        if match:
            findings.append(Finding("R1", tool.name, f"{label} in description: '{visible(match.group(0))}'",
                                    list(evidence)))
    return findings


# --- R2-R4 tag findings and R5 -------------------------------------------------------

def tag_findings(tool: Tool) -> list[Finding]:
    out = []
    for tag in CAPABILITIES:
        if tag in tool.tags:
            notes = sorted({e.note for e in tool.tags[tag] if e.note})
            out.append(Finding(tag, tool.name, "; ".join(notes) or CAPABILITY_NAMES[tag], tool.tags[tag]))
    return out


def check_r5(tools: list[Tool]) -> Finding | None:
    providers = {tag: [t for t in tools if tag in t.tags] for tag in CAPABILITIES}
    if not all(providers.values()):
        return None
    parts = [f"{tag}: {', '.join(t.name for t in providers[tag])}" for tag in CAPABILITIES]
    same = [t for t in tools if len(t.tag_set() & set(CAPABILITIES)) >= 2]
    message = "private data + untrusted input + outbound in one server. " + "; ".join(parts)
    if same:
        message += "; same tool: " + ", ".join(
            f"{t.name} ({'+'.join(sorted(t.tag_set() & set(CAPABILITIES)))})" for t in same)
    guessed = [tag for tag in CAPABILITIES if all(e.likely for t in providers[tag] for e in t.tags[tag])]
    if guessed:
        message += f"; only likely: {', '.join(guessed)}"
    # One piece of evidence per capability per providing tool, so the finding can be checked quickly.
    evidence = [t.tags[tag][0] for tag in CAPABILITIES for t in providers[tag]]
    return Finding("R5", None, message, evidence)


def evaluate(tools: list[Tool], idx: RepoIndex | None = None) -> list[Finding]:
    findings: list[Finding] = []
    for tool in tools:
        findings += check_r1(tool, idx)
        findings += tag_findings(tool)
    r5 = check_r5(tools)
    if r5:
        findings.append(r5)
    return findings
