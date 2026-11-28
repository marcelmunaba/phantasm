"""Clone every corpus server at its pinned commit into scratch/corpus/. Read only.

Safety: each repo is fetched into a fresh `git init` (so no config, hooks or attributes filters
come from the remote), at depth 1, without submodules or Git LFS downloads. Repos with a
`subdir` (multi-server repos) use a sparse checkout of that folder only. Nothing is installed
or run.

    python corpus/clone_corpus.py
"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "scratch" / "corpus"
ENV = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never",
        "-c", "submodule.recurse=false"]


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *SAFE, *args], cwd=cwd, env=ENV, capture_output=True, text=True,
                          timeout=600)


def folder(full_name: str) -> str:
    return full_name.replace("/", "__")


def clone(row: dict) -> str:
    target = DEST / folder(row["full_name"])
    if (target / ".git").exists():
        head = git(target, "rev-parse", "HEAD").stdout.strip()
        if head == row["commit"]:
            return "already cloned"
    target.mkdir(parents=True, exist_ok=True)
    steps = [("init", "-q"), ("remote", "add", "origin", row["url"] + ".git")]
    if row["subdir"]:
        steps += [("sparse-checkout", "set", "--cone", row["subdir"])]
        steps += [("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", row["commit"])]
    else:
        steps += [("fetch", "-q", "--depth", "1", "origin", row["commit"])]
    steps += [("-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD")]
    for step in steps:
        if step[0] == "remote" and git(target, "remote").stdout.strip():
            continue
        proc = git(target, *step)
        if proc.returncode != 0:
            return f"FAILED at git {step[0]}: {proc.stderr.strip()[:200]}"
    head = git(target, "rev-parse", "HEAD").stdout.strip()
    return "ok" if head == row["commit"] else f"FAILED: HEAD is {head}, expected {row['commit']}"


def main() -> int:
    rows = list(csv.DictReader(open(ROOT / "corpus" / "corpus.csv")))
    failures = 0
    for i, row in enumerate(rows, 1):
        status = clone(row)
        failures += status.startswith("FAILED")
        print(f"{i:>2}/{len(rows)} {row['full_name']}: {status}", flush=True)
    print(f"done: {len(rows) - failures} cloned, {failures} failed", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
