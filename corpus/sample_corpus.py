"""Select the evaluation corpus: a seeded, stratified random sample of public Python MCP servers.

Reads GitHub only through the `gh` CLI (search and repository metadata). Never clones, installs
or runs anything. See corpus/SAMPLING.md for the rule this implements.

    python corpus/sample_corpus.py search    # collect candidates into the cache (slow: rate limits)
    python corpus/sample_corpus.py sample    # filter, shuffle per stratum, verify, pin commits
"""

from __future__ import annotations

import base64
import csv
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
CACHE = HERE.parent / "scratch" / "corpus-cache"

# --- the rule (keep in sync with SAMPLING.md) -----------------------------------------

SNAPSHOT_DATE = "2026-11-28"
PUSHED_SINCE = "2026-05-28"  # active in the six months before the snapshot
MIN_STARS = 10
SEED = 20261128
BASE = f"language:Python fork:false archived:false pushed:>={PUSHED_SINCE}"
QUERIES = [
    "mcp server in:name,description",
    "topic:mcp-server",
    "topic:mcp",
    "topic:model-context-protocol",
]
# Star ranges used for search (each must stay under GitHub's 1,000-result cap) ...
SEARCH_RANGES = ["10..15", "16..30", "31..60", "61..100", "101..250", "251..500", "501..2000", ">2000"]
# ... and the four strata the sample is drawn from, with how many servers each contributes.
STRATA = [("10-30", 10, 30, 13), ("31-100", 31, 100, 13), ("101-500", 101, 500, 12),
          ("500+", 501, 10**9, 12)]

# Repos that are not servers someone installs for an agent, judged by whole words in the repo
# name (split on - _ .), so "github" does not match "hub".
ALWAYS_EXCLUDE = {"awesome", "template", "templates", "boilerplate", "cookiecutter", "tutorial",
                  "tutorials", "course", "workshop", "starter", "example", "examples", "demo",
                  "demos", "learn", "learning", "playground", "sample", "samples", "benchmark",
                  "eval", "evals"}
EXCLUDE_UNLESS_SERVER = {"client", "sdk", "framework", "proxy", "gateway", "router", "hub",
                         "registry", "inspector", "bridge", "adapter", "toolkit", "library", "lib",
                         "agent", "agents"}
EXCLUDE_DESCRIPTION = re.compile(r"curated list|collection of|list of (mcp|awesome)|"
                                 r"python sdk|framework for building", re.I)
EXCLUDE_OWNERS = {"modelcontextprotocol"}  # the reference servers (used in dry run 1)
EXCLUDE_REPOS = {"jlowin/fastmcp", "prefecthq/fastmcp"}  # the FastMCP framework itself
# Hand-review exclusions, applied at verification so the draw stays reproducible. Each needs a
# reason that the automatic checks cannot see.
MANUAL_EXCLUDE = {
    "wanxingai/lightagent": "agent framework; its MCP servers are bundled examples "
                            "(mcp/mcpServers/mcpServer_*_sse.py), not a server it ships",
}
MAX_SIZE_KB = 300_000  # larger repos are applications or monorepos, not a server

# Server-side use of the MCP SDK in source code. Importing only the client side (ClientSession,
# mcp.client, fastmcp.Client) means the repo uses MCP servers rather than being one.
MCP_SERVER_IMPORT = re.compile(
    r"^[ \t]*(from[ \t]+mcp\.server\b|import[ \t]+mcp\.server\b|from[ \t]+fastmcp\.server\b"
    r"|from[ \t]+(mcp|fastmcp)[ \t]+import[ \t]*(\([^)]*|[^\n]*)\bFastMCP\b)", re.M)
FASTMCP_MODULE = re.compile(r"^[ \t]*import[ \t]+fastmcp\b", re.M)  # counts only with fastmcp.FastMCP(
MCP_CLIENT_IMPORT = re.compile(r"^[ \t]*(from[ \t]+(mcp|fastmcp)(\.client)?\b|import[ \t]+(mcp|fastmcp)\b)",
                               re.M)
# Code that is not the shipped server: tests, samples, docs, scripts (folders), and demo,
# example or sample files (by whole words in the file name).
NOT_SHIPPED = re.compile(r"(^|/)(tests?|testing|e2e[^/]*|samples?|examples?|demos?|docs?|benchmarks?|"
                         r"scripts|tools/dev|\.github)(/|$)", re.I)
NOT_SHIPPED_FILE = re.compile(r"(^|[_\-.])(demos?|examples?|samples?|tests?)([_\-.]|$)", re.I)
MAX_FILES_READ = 30
# A repo with this many packages whose folder names mention mcp or server holds several
# independent servers; one of them is drawn and scanned on its own.
MULTI_SERVER_MIN = 3
MULTI_SERVER_TRIES = 5


def server_import(text: str) -> str | None:
    m = MCP_SERVER_IMPORT.search(text)
    if m:
        return m.group(0).strip()
    m = FASTMCP_MODULE.search(text)
    if m and re.search(r"\bfastmcp\.FastMCP\s*\(", text):
        return m.group(0).strip()
    return None


def shipped(path: str) -> bool:
    name = path.rsplit("/", 1)[-1][:-3]
    return not NOT_SHIPPED.search(path) and not NOT_SHIPPED_FILE.search(name)


# --- GitHub access ---------------------------------------------------------------------

def gh(path: str, **params) -> dict:
    args = ["gh", "api", "-X", "GET", path] + [x for k, v in params.items() for x in ("-f", f"{k}={v}")]
    for attempt in range(6):
        proc = subprocess.run(args, capture_output=True, text=True)
        if proc.returncode == 0:
            return json.loads(proc.stdout)
        err = proc.stdout + proc.stderr
        if "rate limit" in err.lower() or "secondary" in err.lower():
            time.sleep(30 * (attempt + 1))
            continue
        if "Not Found" in err or "409" in err or "Git Repository is empty" in err:
            return {}
        raise RuntimeError(f"gh api {path} failed: {err.strip()[:300]}")
    raise RuntimeError(f"gh api {path}: still rate-limited")


def raw_file(full_name: str, path: str, ref: str) -> str:
    data = gh(f"repos/{full_name}/contents/{path}", ref=ref)
    if data.get("encoding") == "base64":
        return base64.b64decode(data["content"]).decode("utf-8", errors="replace")
    return ""


# --- stage 1: search ---------------------------------------------------------------------

FIELDS = ["full_name", "html_url", "description", "stargazers_count", "size", "pushed_at",
          "default_branch", "topics", "license", "fork", "archived", "language"]


def search() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / "search.json"
    found: dict[str, dict] = json.loads(out.read_text()) if out.exists() else {}
    for query in QUERIES:
        for stars in SEARCH_RANGES:
            q = f"{query} {BASE} stars:{stars}"
            for page in range(1, 11):
                data = gh("search/repositories", q=q, per_page=100, page=page, sort="stars")
                items = data.get("items", [])
                for item in items:
                    rec = {k: item.get(k) for k in FIELDS}
                    rec["license"] = (item.get("license") or {}).get("spdx_id")
                    found.setdefault(item["full_name"].lower(), rec)
                total = data.get("total_count", 0)
                print(f"{q!r} page {page}: {len(items)} items (total {total}); {len(found)} unique",
                      file=sys.stderr)
                time.sleep(2.2)  # stay under 30 searches per minute
                if len(items) < 100 or page * 100 >= min(total, 1000):
                    if total > 1000:
                        print(f"  WARNING: {total} results exceed the 1,000 cap; split {stars}",
                              file=sys.stderr)
                    break
            out.write_text(json.dumps(found, indent=1))


# --- stage 2: filter, sample, verify, pin -------------------------------------------------

def exclusion_reason(rec: dict) -> str | None:
    owner, name = rec["full_name"].split("/", 1)
    desc = rec.get("description") or ""
    if rec["full_name"].lower() in EXCLUDE_REPOS:
        return "framework"
    if owner.lower() in EXCLUDE_OWNERS:
        return "reference server"
    if rec["stargazers_count"] < MIN_STARS:
        return "too few stars"
    if (rec.get("size") or 0) > MAX_SIZE_KB:
        return "repository too large"
    words = set(re.split(r"[-_.]+", name.lower()))
    if words & ALWAYS_EXCLUDE:
        return "not an installable server (name)"
    if words & EXCLUDE_UNLESS_SERVER and "server" not in name.lower():
        return "not a server (name)"
    if EXCLUDE_DESCRIPTION.search(desc):
        return "not a server (description)"
    return None


def stratum(stars: int) -> str:
    return next(label for label, lo, hi, _ in STRATA if lo <= stars <= hi)


def _likelihood(path: str) -> tuple:
    name = path.lower()
    return (not ("server" in name or "mcp" in name),
            not re.search(r"main|app|tools?|__init__", name), path.count("/"), path)


def _find_server(full: str, commit: str, files: list[str]) -> tuple[str | None, bool]:
    """(evidence of a server import or None, whether a client-only import was seen)."""
    client_only = False
    for path in files[:MAX_FILES_READ]:
        text = raw_file(full, path, commit)
        found = server_import(text)
        if found:
            return f"{path}: {found[:60]}", False
        client_only = client_only or bool(MCP_CLIENT_IMPORT.search(text))
    return None, client_only


def verify(rec: dict) -> tuple[str | None, dict]:
    """Return (reason it is rejected or None, extra fields: commit, evidence, subdir)."""
    full = rec["full_name"]
    if full.lower() in MANUAL_EXCLUDE:
        return f"hand review: {MANUAL_EXCLUDE[full.lower()]}", {}
    commit = gh(f"repos/{full}/commits/{rec['default_branch']}").get("sha")
    if not commit:
        return "empty repository", {}
    blobs = [t["path"] for t in gh(f"repos/{full}/git/trees/{commit}", recursive=1).get("tree", [])
             if t.get("type") == "blob"]
    py = sorted((p for p in blobs if p.endswith(".py") and shipped(p)), key=_likelihood)
    if not py:
        return "no Python source outside tests and samples", {"commit": commit}

    packages = sorted({p.rsplit("/", 1)[0] for p in blobs
                       if p.endswith(("/pyproject.toml", "/setup.py")) and not NOT_SHIPPED.search(p)
                       and re.search(r"mcp|server", p.rsplit("/", 1)[0].rsplit("/", 1)[-1], re.I)})
    if len(packages) >= MULTI_SERVER_MIN:
        order = packages[:]
        random.Random(f"{SEED}:{full.lower()}").shuffle(order)
        for subdir in order[:MULTI_SERVER_TRIES]:
            evidence, _ = _find_server(full, commit, [p for p in py if p.startswith(subdir + "/")])
            if evidence:
                return None, {"commit": commit, "evidence": evidence, "subdir": subdir,
                              "servers_in_repo": len(packages)}
        return "multi-server repo: no server import in the drawn packages", {"commit": commit}

    evidence, client_only = _find_server(full, commit, py)
    if evidence:
        return None, {"commit": commit, "evidence": evidence}
    reason = ("uses MCP only as a client" if client_only
              else f"no MCP server import in the {min(len(py), MAX_FILES_READ)} likeliest files")
    return reason, {"commit": commit}


def sample() -> None:
    found = json.loads((CACHE / "search.json").read_text())
    eligible, excluded = [], []
    for rec in sorted(found.values(), key=lambda r: r["full_name"].lower()):
        reason = exclusion_reason(rec)
        (excluded if reason else eligible).append((rec, reason))

    with open(HERE / "candidates.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["full_name", "stars", "stratum", "excluded_because"])
        for rec, reason in eligible + excluded:
            w.writerow([rec["full_name"], rec["stargazers_count"],
                        stratum(rec["stargazers_count"]) if rec["stargazers_count"] >= MIN_STARS else "",
                        reason or ""])

    rng = random.Random(SEED)
    chosen, rejected = [], []
    for label, _, _, quota in STRATA:
        pool = [rec for rec, _ in eligible if stratum(rec["stargazers_count"]) == label]
        rng.shuffle(pool)
        print(f"stratum {label}: {len(pool)} eligible, need {quota}", file=sys.stderr)
        accepted = 0
        for rank, rec in enumerate(pool, start=1):
            if accepted == quota:
                break
            reason, extra = verify(rec)
            row = {"stratum": label, "draw": rank, "full_name": rec["full_name"],
                   "url": rec["html_url"], "stars": rec["stargazers_count"],
                   "license": rec["license"] or "", "pushed_at": rec["pushed_at"],
                   "commit": extra.get("commit", ""), "subdir": extra.get("subdir", ""),
                   "servers_in_repo": extra.get("servers_in_repo", ""),
                   "evidence": extra.get("evidence", ""),
                   "description": (rec.get("description") or "").replace("\n", " ")[:200]}
            if reason:
                rejected.append({**row, "rejected_because": reason})
            else:
                chosen.append(row)
                accepted += 1
            print(f"  {rank:>3} {rec['full_name']}: {reason or 'OK ' + row['evidence']}", file=sys.stderr)

    cols = ["stratum", "draw", "full_name", "url", "stars", "license", "pushed_at", "commit",
            "subdir", "servers_in_repo", "evidence", "description"]
    with open(HERE / "corpus.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(chosen)
    with open(HERE / "rejected.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols + ["rejected_because"])
        w.writeheader()
        w.writerows(rejected)
    print(f"{len(chosen)} chosen, {len(rejected)} drawn but rejected", file=sys.stderr)


if __name__ == "__main__":
    {"search": search, "sample": sample}[sys.argv[1]]()
