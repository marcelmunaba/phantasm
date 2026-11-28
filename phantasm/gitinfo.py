"""Read the checked-out commit of a scanned repo without running git.

A scanned repo is untrusted, and its .git/config can make git run commands (for example
core.fsmonitor), so the commit is read from the files in .git directly.
"""

from __future__ import annotations

import re
from pathlib import Path

_SHA = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")


def head_commit(path: Path) -> str | None:
    """Commit of the git checkout containing `path` (the nearest folder with a .git entry),
    so a server in a monorepo subfolder still gets its repo's commit."""
    for root in (path, *path.parents):
        if (root / ".git").exists():
            return _read_head(root)
    return None


def _read_head(root: Path) -> str | None:
    git = root / ".git"
    try:
        if git.is_file():  # worktree or submodule: "gitdir: <path>"
            text = git.read_text().strip()
            if not text.startswith("gitdir:"):
                return None
            git = (root / text[len("gitdir:"):].strip()).resolve()
        head = (git / "HEAD").read_text().strip()
        if _SHA.match(head):
            return head  # detached HEAD, e.g. after `git checkout <commit>`
        if not head.startswith("ref: "):
            return None
        ref = head[5:].strip()
        common = git
        if (git / "commondir").is_file():  # worktrees keep refs in the main .git
            common = (git / (git / "commondir").read_text().strip()).resolve()
        for base in (git, common):
            ref_file = base / ref
            if ref_file.is_file():
                sha = ref_file.read_text().strip()
                return sha if _SHA.match(sha) else None
        packed = common / "packed-refs"
        if packed.is_file():
            for line in packed.read_text().splitlines():
                parts = line.split(" ", 1)
                if len(parts) == 2 and parts[1] == ref and _SHA.match(parts[0]):
                    return parts[0]
    except (OSError, UnicodeDecodeError):
        return None
    return None
