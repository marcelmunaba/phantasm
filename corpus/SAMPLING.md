# Corpus sampling rule

The corpus is a seeded, stratified random sample of 50 public Python MCP servers on GitHub,
taken on **2026-11-28**. `corpus/sample_corpus.py` implements this rule exactly; rerunning it against
the cached search results reproduces the sample. Only GitHub metadata and a few files per repo
are read through the API. Nothing is cloned, installed or run during selection.

## 1. Candidates

GitHub repository search, every combination of these queries and star ranges (split so that no
search hits GitHub's 1,000-result cap):

- `mcp server in:name,description`
- `topic:mcp-server`
- `topic:mcp`
- `topic:model-context-protocol`

each with `language:Python fork:false archived:false pushed:>=2026-05-28`, i.e. primary language
Python, not a fork, not archived, and pushed to in the six months before the snapshot.

## 2. Exclusions (before sampling)

A repo is dropped when any of these holds:

- fewer than **10 stars** (a minimal signal that someone besides the author uses it);
- larger than **300 MB** (applications or monorepos, not a server);
- owned by `modelcontextprotocol` (the reference servers, used in dry run 1) or is the FastMCP
  framework itself;
- its name contains a word that marks a non-installable repo: awesome, template, boilerplate,
  cookiecutter, tutorial, course, workshop, starter, example, demo, learn, playground, sample,
  benchmark, eval;
- its name contains a word that marks a non-server, unless the name also contains "server":
  client, sdk, framework, proxy, gateway, router, hub, registry, inspector, bridge, adapter,
  toolkit, library, lib, agent;
- its description says it is a curated list, a collection, an SDK or a framework.

Names are split on `-`, `_` and `.`, so "github" does not match "hub".

## 3. Strata and draw

Eligible repos are split by stars at snapshot time, and a fixed number is drawn from each, so
both small and widely used servers are represented:

| Stratum | Stars | Drawn |
| --- | --- | --- |
| small | 10-30 | 13 |
| medium | 31-100 | 13 |
| large | 101-500 | 12 |
| popular | 500+ | 12 |

Within each stratum the eligible repos are sorted by name and shuffled with
`random.Random(20261128)` (one generator, strata in the order above). Repos are taken in that
order until the stratum's quota is met, skipping any that fail verification.

## 4. Verification (in draw order)

A drawn repo is accepted when, at its default branch's commit at snapshot time, a Python file
that ships with it imports the **server** side of the MCP SDK: `mcp.server` (including
`mcp.server.fastmcp`), `fastmcp.server`, `FastMCP` from `mcp` or `fastmcp`, or `import fastmcp`
together with a `fastmcp.FastMCP(...)` call.

- Code that doesn't ship doesn't count: folders named tests, testing, e2e, samples, examples,
  demos, docs, benchmarks, scripts or `.github`, and files whose name contains the word demo,
  example, sample or test (e.g. `mcpServer_demo_stdio.py`).
- Up to 30 files are read, the likeliest first (paths containing "server" or "mcp", then "main",
  "app", "tools" or `__init__`, then the shallowest).
- A repo that imports only the client side (`ClientSession`, `mcp.client`, `fastmcp.Client`) is
  rejected as an MCP client, not a server.

A declared dependency on `mcp` is not enough: a first version of the check accepted repos whose
`pyproject.toml` merely mentioned "MCP" in its description, lock files listing `mcp` as a
transitive dependency, and agent frameworks that use MCP as clients.

**Multi-server repos.** A repo with 3 or more packages (folders with their own `pyproject.toml`
or `setup.py`) whose folder name mentions "mcp" or "server" holds several independent servers.
Scanning it whole would mix unrelated servers and could fire R5 falsely, so one package is drawn
at random (`random.Random("20261128:<owner>/<repo>")`, trying up to 5) and only that folder is the
unit of analysis. `corpus.csv` records it in `subdir`, with the number of packages found in
`servers_in_repo`.

**Hand-review exclusions.** Some non-servers pass every automatic check. They are listed in
`MANUAL_EXCLUDE` in `sample_corpus.py`, each with its reason, and rejected at verification so
the draw stays reproducible:

| Repo | Reason |
| --- | --- |
| wanxingai/LightAgent | agent framework; its MCP servers are bundled examples, not a server it ships |

Rejected draws are listed in `rejected.csv` with the reason, so the skips are visible.

## 5. Pinning

Each accepted repo is pinned to the commit its default branch pointed to at verification time.
Scans and labels refer to that commit, never to a moving branch.

## 6. Use of the repositories

- **No redistribution.** The corpus is published as names, URLs and pinned commits only. Cloned
  code stays in the git-ignored `scratch/` folder and is never committed or shared; anyone
  reproducing the study clones from the pinned commits. Short excerpts may be quoted as evidence
  for a finding. At selection, 47 of the 50 repos had an open-source license (MIT, Apache-2.0,
  MPL-2.0, AGPL-3.0); 2 had none and 1 an unrecognized license, so for those all rights are
  reserved and nothing beyond short quotation is reproduced.
- **Read only.** Servers are cloned and statically analyzed; they are never installed or run,
  and no service they talk to is contacted.
- **Responsible disclosure.** A finding that looks like a real, exploitable weakness is reported
  privately to the maintainer (GitHub private vulnerability reporting or the `SECURITY.md`
  contact) before any details are published, with time to fix it (90 days by default).
- **Pseudonymous reporting.** Published per-server results refer to servers by stratum and
  number (e.g. "server 37, 101-500 stars"), not by name; precision is reported in aggregate.
- **Minimal personal data.** Only what `corpus.csv` holds is kept; nothing about the people
  behind the repos is collected.

## Files

| File | Contents |
| --- | --- |
| `sample_corpus.py` | the rule as code |
| `candidates.csv` | every repo the searches found, its stratum and why it was excluded, if it was |
| `corpus.csv` | the 50 accepted repos: stratum, draw rank, URL, stars, license, pinned commit, the folder scanned for multi-server repos, SDK evidence |
| `rejected.csv` | repos drawn but rejected at verification, with the reason |

## Known biases

- Search only finds repos that say "mcp server" in their name or description, or carry an MCP
  topic; servers described otherwise are missed.
- Stars at snapshot time define the strata; they favor older and better-promoted repos.
- The name and description filters are heuristics; a few real servers may be dropped and a few
  non-servers may pass. The hand review of the sample checks for the latter.
- Primary language must be Python, so Python servers inside mostly-TypeScript repos are missed.
- Repos that are mainly an application, library or agent but also ship an MCP server are kept
  (people do install them as servers); they are larger than single-purpose servers.
