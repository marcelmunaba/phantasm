"""Data types shared by every stage of the scanner."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .review import Review

# Capability tags a tool can carry. R1 and R5 are rules, not per-tool tags.
CAPABILITIES = ("R2", "R3", "R4")


@dataclass
class Evidence:
    """One place in the source that justifies a tag or finding."""

    file: str  # path relative to the scanned repo
    line: int
    code: str  # the source line, verbatim
    via: list[str] = field(default_factory=list)  # call chain, e.g. ["read_inbox", "_login"]
    note: str = ""  # why this line counts, e.g. "sends email"
    could_be: list[str] = field(default_factory=list)  # for a lost trail: tags it might have added
    likely: bool = False  # rests on a general rule (a signed-in library), not a known call

    def to_dict(self) -> dict:
        return {"file": self.file, "line": self.line, "code": self.code, "via": self.via, "note": self.note,
                "likely": self.likely}


@dataclass
class Tool:
    """An MCP tool handler found in the source."""

    name: str
    description: str
    params: list[str]
    file: str
    line: int
    node: ast.AST | None = field(default=None, repr=False)  # function or branch body to analyze
    # Variable names inside `node` that hold tool-argument data. None means `params`.
    # Differs for low-level handlers, where arguments arrive in one dict (e.g. `arguments`).
    inputs: list[str] | None = field(default=None, repr=False)
    description_line: int | None = None  # where the description text starts, for R1 evidence
    # Low-level tools: the call_tool function the branch sits in. All tools: functions enclosing
    # the tool's code, outermost first, whose local variables (clients, databases) it may use.
    handler: ast.AST | None = field(default=None, repr=False)
    enclosing: list[ast.AST] = field(default_factory=list, repr=False)
    tags: dict[str, list[Evidence]] = field(default_factory=dict)  # "R2" -> evidence
    unfollowed: list[Evidence] = field(default_factory=list)  # calls that could matter but were lost

    def tag_set(self) -> set[str]:
        return set(self.tags)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "params": self.params,
            "file": self.file,
            "line": self.line,
            "tags": sorted(self.tags),
            "unfollowed": [e.to_dict() for e in self.unfollowed],
        }


@dataclass
class Finding:
    """A reported result: a tag on a tool (R2-R4) or a rule that fired (R1, R5)."""

    rule: str  # "R1".."R5"
    tool: str | None  # None for server-level findings such as R5
    message: str
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def id(self) -> str:
        """Stable id for hand-labeling: rule, tool and first evidence location."""
        loc = f"{self.evidence[0].file}:{self.evidence[0].line}" if self.evidence else "-"
        return f"{self.rule}:{self.tool or '-'}:{loc}"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "rule": self.rule,
            "tool": self.tool,
            "message": self.message,
            "evidence": [e.to_dict() for e in self.evidence],
        }


@dataclass
class ServerReport:
    """Everything the scanner found in one server repo."""

    server: str
    path: str
    tools: list[Tool] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)  # e.g. "tools not found", syntax errors
    commit: str | None = None  # git commit of the scanned repo, if it is a git checkout
    scanner_version: str = ""
    review: Review | None = None  # a local model's guesses, if asked for; never part of the findings

    @property
    def rules_fired(self) -> set[str]:
        return {f.rule for f in self.findings}

    @property
    def tags(self) -> dict[str, set[str]]:
        return {t.name: t.tag_set() for t in self.tools}

    def to_dict(self) -> dict:
        return {
            "server": self.server,
            "path": self.path,
            "commit": self.commit,
            "scanner_version": self.scanner_version,
            "tools": [t.to_dict() for t in self.tools],
            "findings": [f.to_dict() for f in self.findings],
            "errors": self.errors,
            **({"review": self.review.to_dict()} if self.review else {}),
        }
